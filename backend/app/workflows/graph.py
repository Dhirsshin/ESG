"""LangGraph state machine + orchestrator (start / execute / resume).
Checkpoints are written to the DB after every node by BaseAgent; resume re-enters the
graph with the saved state and each finished agent short-circuits."""
import json, uuid
from typing import TypedDict
from langgraph.graph import StateGraph, START, END
from .. import db
from ..core import faults, registry
from ..core.base_agent import AgentFailure


class WFState(TypedDict, total=False):
    run_id: str
    objective: str
    params: dict
    company: str
    period: str
    framework: str
    questionnaire_id: int
    plan: list
    web_queries: list
    research_notes: str
    candidate_urls: list
    scraped_sources: list
    documents: list
    evidence: list
    metrics: list
    answers: list
    calculations: list
    conflicts: list
    compliance_findings: list
    report: dict
    errors: list
    approvals: list
    completed: list
    paused: bool


def build_graph(agent_names: list[str]):
    g = StateGraph(WFState)
    for n in agent_names:
        inst = registry.get(n)
        g.add_node(n, lambda s, _a=inst: _a(s))
    g.add_edge(START, agent_names[0])
    for a, b in zip(agent_names, agent_names[1:]):
        g.add_edge(a, b)
    g.add_edge(agent_names[-1], END)
    return g.compile()


def start_workflow(objective: str, pipeline: list[str], params: dict | None = None) -> str:
    for n in pipeline:
        registry.get(n)  # fail fast on unknown agent
    run_id = uuid.uuid4().hex[:12]
    db.execute("INSERT INTO workflow_runs(id,objective,status,params,pipeline,started_at) VALUES(?,?,?,?,?,?)",
               (run_id, objective, "pending", db.dumps(params or {}), json.dumps(pipeline), db.now()))
    db.audit(run_id, "workflow", run_id, "created", "user", {"objective": objective, "pipeline": pipeline})
    return run_id


def execute(run_id: str):
    row = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (run_id,))
    pipeline = json.loads(row["pipeline"])
    state = json.loads(row["checkpoint"]) if row["checkpoint"] else {
        "run_id": run_id, "objective": row["objective"], "params": json.loads(row["params"] or "{}"),
        "completed": [], "errors": []}
    db.execute("UPDATE workflow_runs SET status='running', failed_node=NULL, error=NULL WHERE id=?", (run_id,))
    try:
        final = build_graph(pipeline).invoke(state)
        if final.get("paused"):
            db.execute("UPDATE workflow_runs SET status='paused', checkpoint=? WHERE id=?",
                       (db.dumps(final, 5_000_000), run_id))
            db.audit(run_id, "workflow", run_id, "paused")
        else:
            db.execute("UPDATE workflow_runs SET status='completed', ended_at=?, checkpoint=? WHERE id=?",
                       (db.now(), db.dumps(final, 5_000_000), run_id))
            db.audit(run_id, "workflow", run_id, "completed")
    except AgentFailure as e:
        db.execute("UPDATE workflow_runs SET status='failed', failed_node=?, error=?, ended_at=? WHERE id=?",
                   (e.agent, repr(e.cause), db.now(), run_id))
        db.audit(run_id, "workflow", run_id, "failed", detail={"node": e.agent, "error": repr(e.cause)})
    except Exception as e:  # unexpected orchestration error
        db.execute("UPDATE workflow_runs SET status='failed', error=?, ended_at=? WHERE id=?",
                   (repr(e), db.now(), run_id))
        db.audit(run_id, "workflow", run_id, "failed", detail={"error": repr(e)})


def resume(run_id: str, actor: str = "user"):
    row = db.query_one("SELECT status, checkpoint FROM workflow_runs WHERE id=?", (run_id,))
    if not row or row["status"] not in ("failed", "paused"):
        raise ValueError("Only failed or paused workflows can be resumed")
    if row["checkpoint"]:
        ckpt = json.loads(row["checkpoint"])
        if ckpt.get("paused"):
            ckpt["paused"] = False
            db.execute("UPDATE workflow_runs SET checkpoint=? WHERE id=?", (db.dumps(ckpt, 5_000_000), run_id))
    faults.clear()  # demo: operator fixes the cause, then resumes
    db.audit(run_id, "workflow", run_id, "resumed", actor)
    execute(run_id)
