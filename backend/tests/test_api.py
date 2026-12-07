from fastapi.testclient import TestClient
from app.main import app


def test_api_failure_and_resume_flow():
    with TestClient(app) as c:   # lifespan inits DB + syncs registry
        assert {a["name"] for a in c.get("/agents").json()} >= {"alpha", "beta", "gamma"}
        c.post("/faults", json={"agent": "beta"})
        rid = c.post("/workflows", json={"objective": "demo", "pipeline": ["alpha", "beta", "gamma"]}).json()["run_id"]
        assert c.get(f"/workflows/{rid}").json()["status"] == "failed"
        assert c.get(f"/workflows/{rid}").json()["failed_node"] == "beta"
        c.post(f"/workflows/{rid}/resume")
        wf = c.get(f"/workflows/{rid}").json()
        assert wf["status"] == "completed" and wf["completed"] == ["alpha", "beta", "gamma"]
        assert len(c.get("/traces", params={"run_id": rid}).json()) == 6   # alpha, beta x3 failed, beta ok, gamma
        assert any(r["agent"] == "beta" and r["failures"] == 3 for r in c.get("/metrics/summary").json()["per_agent"])
        assert c.post(f"/workflows/{rid}/resume").status_code == 409
