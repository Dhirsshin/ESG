import json
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from . import config, db, agents_loader  # noqa: F401
from .agents.document_extraction import register_document_file
from .core import faults, registry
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
