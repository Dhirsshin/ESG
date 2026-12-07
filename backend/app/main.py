import json
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from . import config, db, agents_loader  # noqa: F401
from .agents.document_extraction import register_document_file
from .agents.esg_mapping import load_or_create_questionnaire
from .core import faults, registry
from .engines.emission_factors import seed_emission_factors
from .pipelines import default_pipeline
from .rag.retriever import hybrid_search
from .workflows import graph


@asynccontextmanager
async def lifespan(app):
    db.init_db()
    registry.sync_to_db()
    yield

app = FastAPI(title="ESG Sustainability Intelligence Platform", lifespan=lifespan)


class StartReq(BaseModel):
    objective: str
    pipeline: list[str] | None = None
    params: dict = {}


class FaultReq(BaseModel):
    agent: str | None = None  # None => clear all


class ResolveConflictReq(BaseModel):
    resolved_value: str
    resolved_by: str = "reviewer"
    decision: str = "approved"
    note: str = ""


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/agents")
def agents():
    rows = db.query("SELECT * FROM agents ORDER BY name")
    for r in rows:
        for k in ("input_schema", "output_schema", "tools"):
            r[k] = json.loads(r[k]) if r[k] else None
    return rows


@app.post("/workflows")
def start(req: StartReq, bg: BackgroundTasks):
    pipeline = req.pipeline or default_pipeline()
    if not pipeline:
        raise HTTPException(400, "No agents registered")
    try:
        run_id = graph.start_workflow(req.objective, pipeline, req.params)
    except KeyError as e:
        raise HTTPException(400, str(e))
    bg.add_task(graph.execute, run_id)
    return {"run_id": run_id, "status": "pending"}


@app.get("/workflows")
def list_runs():
    return db.query("SELECT id,objective,status,failed_node,error,started_at,ended_at "
                    "FROM workflow_runs ORDER BY started_at DESC")


@app.get("/workflows/{run_id}")
def get_run(run_id: str):
    row = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (run_id,))
    if not row:
        raise HTTPException(404, "Unknown run")
    row["pipeline"] = json.loads(row["pipeline"])
    row["checkpoint"] = json.loads(row["checkpoint"]) if row["checkpoint"] else None
    row["completed"] = (row["checkpoint"] or {}).get("completed", [])
    return row


@app.post("/workflows/{run_id}/resume")
def resume(run_id: str, bg: BackgroundTasks):
    try:
        row = db.query_one("SELECT status FROM workflow_runs WHERE id=?", (run_id,))
        if not row or row["status"] not in ("failed", "paused"):
            raise ValueError("Only failed or paused workflows can be resumed")
    except ValueError as e:
        raise HTTPException(409, str(e))
    bg.add_task(graph.resume, run_id)
    return {"run_id": run_id, "status": "resuming"}


@app.get("/traces")
def traces(run_id: str | None = None):
    if run_id:
        return db.query("SELECT * FROM agent_runs WHERE run_id=? ORDER BY id", (run_id,))
    return db.query("SELECT * FROM agent_runs ORDER BY id DESC LIMIT 200")


@app.get("/audit")
def audit(run_id: str):
    return db.query("SELECT * FROM audit_log WHERE run_id=? ORDER BY id", (run_id,))


@app.get("/metrics/summary")
def metrics_summary():
    per_agent = db.query(
        "SELECT agent, COUNT(*) attempts, SUM(status='failed') failures, SUM(retries>0) retried, "
        "COALESCE(SUM(tokens_in),0) tokens_in, COALESCE(SUM(tokens_out),0) tokens_out, "
        "COALESCE(SUM(cost),0) cost, COALESCE(AVG(latency_ms),0) avg_latency_ms "
        "FROM agent_runs GROUP BY agent")
    return {"per_agent": per_agent,
            "totals": db.query_one("SELECT COALESCE(SUM(tokens_in),0) tokens_in, COALESCE(SUM(tokens_out),0) tokens_out, "
                                   "COALESCE(SUM(cost),0) cost, COUNT(*) llm_calls FROM llm_calls")}


@app.get("/faults")
def get_faults():
    return {"active": faults.active()}


@app.post("/faults")
def set_fault(req: FaultReq):
    faults.inject(req.agent) if req.agent else faults.clear()
    return {"active": faults.active()}


@app.post("/documents/upload")
async def upload_document(
    file: UploadFile = File(...),
    company: str = Form(""),
    period: str = Form(""),
    source_type: str = Form("primary"),
):
    upload_dir = Path(config.UPLOAD_DIR)
    upload_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(file.filename or "upload.bin").name
    dest = upload_dir / safe_name
    content = await file.read()
    dest.write_bytes(content)
    doc = register_document_file(dest, company=company, period=period, source_type=source_type, filename=safe_name)
    return doc


@app.get("/documents")
def list_documents():
    return db.query("SELECT * FROM documents ORDER BY id DESC")


@app.get("/metrics")
def list_metrics(run_id: str | None = None, doc_id: int | None = None):
    if run_id and doc_id is not None:
        return db.query("SELECT * FROM metrics WHERE run_id=? AND doc_id=? ORDER BY id", (run_id, doc_id))
    if run_id:
        return db.query("SELECT * FROM metrics WHERE run_id=? ORDER BY id", (run_id,))
    if doc_id is not None:
        return db.query("SELECT * FROM metrics WHERE doc_id=? ORDER BY id", (doc_id,))
    return db.query("SELECT * FROM metrics ORDER BY id DESC LIMIT 500")


@app.get("/rag/search")
def rag_search(
    q: str,
    top_k: int = 8,
    period: str | None = None,
    company: str | None = None,
    facility: str | None = None,
    source_type: str | None = None,
):
    return hybrid_search(q, top_k=top_k, period=period, company=company, facility=facility, source_type=source_type)


@app.get("/questionnaires")
def list_questionnaires():
    return db.query("SELECT * FROM questionnaires ORDER BY id DESC")


@app.post("/questionnaires/upload")
async def upload_questionnaire(file: UploadFile = File(...), framework: str = Form("BRSR")):
    upload_dir = Path(config.UPLOAD_DIR)
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest = upload_dir / Path(file.filename or "questionnaire.xlsx").name
    dest.write_bytes(await file.read())
    qid = load_or_create_questionnaire(dest)
    return db.query_one("SELECT * FROM questionnaires WHERE id=?", (qid,))


@app.get("/questionnaires/{qid}/answers")
def questionnaire_answers(qid: int, run_id: str | None = None):
    sql = (
        "SELECT a.*, q.q_ref, q.text AS question_text, q.section, q.expected_type "
        "FROM answers a JOIN questions q ON q.id = a.question_id "
        "WHERE q.questionnaire_id=?"
    )
    params: list = [qid]
    if run_id:
        sql += " AND a.run_id=?"
        params.append(run_id)
    sql += " ORDER BY q.id, a.id DESC"
    rows = db.query(sql, tuple(params))
    for r in rows:
        r["evidence"] = db.query(
            "SELECT e.*, c.page_or_cell, d.filename FROM evidence e "
            "LEFT JOIN chunks c ON c.id = e.chunk_id "
            "LEFT JOIN documents d ON d.id = c.doc_id WHERE e.answer_id=?",
            (r["id"],),
        )
    return rows


@app.get("/answers/{aid}/lineage")
def answer_lineage(aid: int):
    ans = db.query_one(
        "SELECT a.*, q.q_ref, q.text AS question_text, q.section, q.questionnaire_id "
        "FROM answers a JOIN questions q ON q.id = a.question_id WHERE a.id=?",
        (aid,),
    )
    if not ans:
        raise HTTPException(404, "Answer not found")
    agent_run = db.query_one("SELECT * FROM agent_runs WHERE id=?", (ans["agent_run_id"],)) if ans["agent_run_id"] else None
    ev = db.query(
        "SELECT e.*, c.text AS chunk_text, c.page_or_cell, c.doc_id, d.filename, d.source_type, "
        "m.name AS metric_name, m.value AS metric_value, m.unit AS metric_unit, m.ref AS metric_ref "
        "FROM evidence e "
        "LEFT JOIN chunks c ON c.id = e.chunk_id "
        "LEFT JOIN documents d ON d.id = c.doc_id "
        "LEFT JOIN metrics m ON m.id = e.metric_id "
        "WHERE e.answer_id=?",
        (aid,),
    )
    calcs = db.query("SELECT * FROM calculations WHERE run_id=?", (ans["run_id"],))
    conflicts = db.query("SELECT * FROM conflicts WHERE run_id=?", (ans["run_id"],))
    approvals = db.query("SELECT * FROM approvals WHERE run_id=?", (ans["run_id"],))
    return {
        "answer": ans,
        "agent_run": agent_run,
        "evidence": ev,
        "calculations": calcs,
        "conflicts": conflicts,
        "approvals": approvals,
    }


@app.get("/calculations")
def list_calculations(run_id: str | None = None):
    rows = (
        db.query("SELECT * FROM calculations WHERE run_id=? ORDER BY id", (run_id,))
        if run_id
        else db.query("SELECT * FROM calculations ORDER BY id DESC LIMIT 200")
    )
    for r in rows:
        r["inputs"] = json.loads(r["inputs"]) if r["inputs"] else {}
    return rows


@app.get("/emission-factors")
def list_emission_factors():
    return seed_emission_factors()


@app.get("/conflicts")
def list_conflicts(run_id: str | None = None):
    rows = (
        db.query("SELECT * FROM conflicts WHERE run_id=? ORDER BY id", (run_id,))
        if run_id
        else db.query("SELECT * FROM conflicts ORDER BY id DESC LIMIT 200")
    )
    for r in rows:
        r["candidates"] = json.loads(r["candidates"]) if r["candidates"] else []
    return rows


@app.post("/conflicts/{cid}/resolve")
def resolve_conflict(cid: int, req: ResolveConflictReq):
    row = db.query_one("SELECT * FROM conflicts WHERE id=?", (cid,))
    if not row:
        raise HTTPException(404, "Conflict not found")
    now = db.now()
    db.execute(
        "UPDATE conflicts SET status='resolved', resolved_value=?, resolved_by=?, resolved_at=? WHERE id=?",
        (req.resolved_value, req.resolved_by, now, cid),
    )
    db.execute(
        "INSERT INTO approvals(run_id,conflict_id,user,decision,note,at) VALUES(?,?,?,?,?,?)",
        (row["run_id"], cid, req.resolved_by, req.decision, req.note, now),
    )
    open_left = db.query("SELECT id FROM conflicts WHERE run_id=? AND status='open'", (row["run_id"],))
    if not open_left:
        db.execute("UPDATE answers SET status='answered' WHERE run_id=? AND status='Needs review'", (row["run_id"],))
    db.audit(row["run_id"], "conflict", cid, "resolved", req.resolved_by, {"resolved_value": req.resolved_value})
    return db.query_one("SELECT * FROM conflicts WHERE id=?", (cid,))


@app.get("/compliance")
def list_compliance(run_id: str | None = None):
    rows = (
        db.query("SELECT * FROM compliance_findings WHERE run_id=? ORDER BY id", (run_id,))
        if run_id
        else db.query("SELECT * FROM compliance_findings ORDER BY id DESC LIMIT 200")
    )
    for r in rows:
        r["evidence_ids"] = json.loads(r["evidence_ids"]) if r["evidence_ids"] else []
    return rows


@app.get("/evaluation")
def get_evaluation():
    eval_path = config.ROOT.parent / "eval" / "results.json"
    if not eval_path.exists():
        eval_path = config.ROOT / "eval" / "results.json"
    if not eval_path.exists():
        return {"status": "not_run", "scores": {}}
    return json.loads(eval_path.read_text(encoding="utf-8"))
