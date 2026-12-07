import json
from app import db
from app.core import faults
from app.workflows import graph


def run(pipeline):
    rid = graph.start_workflow("test objective", pipeline)
    graph.execute(rid)
    return rid


def test_success_path_logs_everything():
    rid = run(["alpha", "beta", "gamma"])
    wf = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (rid,))
    assert wf["status"] == "completed"
    state = json.loads(wf["checkpoint"])
    assert state["report"]["summary_value"] == 20
    assert state["completed"] == ["alpha", "beta", "gamma"]
    runs = db.query("SELECT * FROM agent_runs WHERE run_id=? ORDER BY id", (rid,))
    assert [r["agent"] for r in runs] == ["alpha", "beta", "gamma"]
    assert all(r["status"] == "success" and r["latency_ms"] is not None for r in runs)
    assert db.query("SELECT 1 FROM audit_log WHERE run_id=? AND action='completed'", (rid,))


def test_failure_retries_then_resume_skips_completed_work():
    faults.inject("beta")
    rid = run(["alpha", "beta", "gamma"])
    wf = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (rid,))
    assert wf["status"] == "failed" and wf["failed_node"] == "beta"
    beta_runs = db.query("SELECT * FROM agent_runs WHERE run_id=? AND agent='beta'", (rid,))
    assert len(beta_runs) == 3 and all(r["status"] == "failed" for r in beta_runs)
    assert db.query_one("SELECT status FROM agents WHERE name='beta'")["status"] == "failed"

    graph.resume(rid)  # clears the fault, re-enters the graph
    wf = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (rid,))
    assert wf["status"] == "completed"
    # alpha was NOT re-executed on resume
    assert len(db.query("SELECT 1 FROM agent_runs WHERE run_id=? AND agent='alpha'", (rid,))) == 1
    assert json.loads(wf["checkpoint"])["report"]["summary_value"] == 20
    assert db.query("SELECT 1 FROM audit_log WHERE run_id=? AND action='resumed'", (rid,))


def test_invalid_output_fails_fast_without_retry():
    rid = run(["badout"])
    wf = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (rid,))
    assert wf["status"] == "failed" and wf["failed_node"] == "badout"
    assert len(db.query("SELECT 1 FROM agent_runs WHERE run_id=?", (rid,))) == 1


def test_unknown_agent_rejected():
    import pytest
    with pytest.raises(KeyError):
        graph.start_workflow("x", ["nope"])
