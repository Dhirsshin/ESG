from fastapi.testclient import TestClient

from app import db
from app.agents.compliance import ComplianceAgent
from app.agents.verification import VerificationAgent
from app.compliance.engine import evaluate_compliance, load_framework
from app.core import registry
from app.core.base_agent import BaseAgent
from app.main import app


class PostVerifyStep(BaseAgent):
    name = "post_verify"
    description = "Runs after verification resume"

    def run(self, inputs, state):
        return {"report": {"done_after_approval": True}}


def test_compliance_distinguishes_missing_vs_non_compliant_vs_not_applicable():
    fw = load_framework()
    metrics = [
        {"id": 1, "name": "scope_1_emissions", "normalized_value": 1200.0},
        {"id": 2, "name": "fatalities", "normalized_value": 2.0},  # violates max_value=0 -> Non-compliant
    ]
    # software sector excludes hazardous_waste; immaterial topic excludes ltifr
    profile = {"listed": True, "sector": "software", "immaterial_topics": ["ltifr"]}
    findings = evaluate_compliance(fw, metrics, [], company_profile=profile)
    by_id = {f["requirement_id"]: f for f in findings}

    assert by_id["BRSR-P6-E1"]["status"] == "Compliant"
    assert by_id["BRSR-P6-E2"]["status"] == "Disclosure missing"
    assert by_id["BRSR-P3-S1"]["status"] == "Non-compliant"
    assert by_id["BRSR-P6-W2"]["status"] == "Not applicable"
    assert by_id["BRSR-P3-S2"]["status"] == "Not applicable"


def test_conflict_detection_pauses_workflow_and_resume_after_resolve():
    registry.register(VerificationAgent)
    registry.register(ComplianceAgent)
    registry.register(PostVerifyStep)
    registry.sync_to_db()

    # Seed conflicting Scope 1 metrics (1200 vs 1800 tCO2e, actual vs estimated)
    m1 = {
        "id": 10, "doc_id": 1, "name": "scope_1_emissions", "value": 1200.0, "unit": "tCO2e",
        "normalized_value": 1200.0, "normalized_unit": "tCO2e", "period": "FY2024-25",
        "facility": "Pune", "boundary": "operational_control", "actual_or_estimated": "actual",
        "ref": "p.10", "quote_snippet": "Scope 1 emissions 1200 tCO2e",
    }
    m2 = {
        "id": 11, "doc_id": 2, "name": "scope_1_emissions", "value": 1800.0, "unit": "tCO2e",
        "normalized_value": 1800.0, "normalized_unit": "tCO2e", "period": "FY2024-25",
        "facility": "Pune", "boundary": "operational_control", "actual_or_estimated": "estimated",
        "ref": "p.3", "quote_snippet": "Scope 1 emissions 1800 tCO2e (est)",
    }

    with TestClient(app) as client:
        rid = client.post(
            "/workflows",
            json={"objective": "Verify and comply", "pipeline": ["compliance", "verification", "post_verify"]},
        ).json()["run_id"]
        # Wait: BackgroundTasks runs synchronously in TestClient, so inject metrics directly before run
        # Actually, let's insert metrics into DB for a second run or pass via DB!
        wf = client.get(f"/workflows/{rid}").json()
        assert wf["status"] == "completed"  # no metrics -> no conflicts

        # Now run with conflicting metrics in DB by inserting metrics right after start_workflow
        from app.workflows import graph
        rid2 = graph.start_workflow("Verify conflict pause", ["verification", "post_verify"])
        for m in (m1, m2):
            db.execute(
                "INSERT INTO metrics(doc_id,run_id,name,value,unit,normalized_value,normalized_unit,"
                "period,facility,boundary,actual_or_estimated,ref,quote_snippet,confidence) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (m["doc_id"], rid2, m["name"], m["value"], m["unit"], m["normalized_value"], m["normalized_unit"],
                 m["period"], m["facility"], m["boundary"], m["actual_or_estimated"], m["ref"], m["quote_snippet"], 0.9),
            )
        graph.execute(rid2)

        wf2 = client.get(f"/workflows/{rid2}").json()
        assert wf2["status"] == "paused"
        assert "verification" in wf2["completed"]
        assert "post_verify" not in wf2["completed"]

        conflicts = client.get("/conflicts", params={"run_id": rid2}).json()
        assert len(conflicts) == 1
        assert conflicts[0]["status"] == "open"
        assert "value_mismatch" in conflicts[0]["conflict_type"]

        res = client.post(
            f"/conflicts/{conflicts[0]['id']}/resolve",
            json={"resolved_value": "1200 tCO2e", "resolved_by": "esg_lead", "note": "Use audited actual"},
        )
        assert res.status_code == 200
        assert res.json()["status"] == "resolved"

        res2 = client.post(f"/workflows/{rid2}/resume")
        assert res2.status_code == 200
        wf2_after = client.get(f"/workflows/{rid2}").json()
        assert wf2_after["status"] == "completed"
        assert wf2_after["checkpoint"]["report"]["done_after_approval"] is True
