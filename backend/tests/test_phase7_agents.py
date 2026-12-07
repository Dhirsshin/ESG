import importlib
import json
from pathlib import Path
import httpx

from app import config, db
from app.agents import (
    calculation,
    compliance,
    document_extraction,
    esg_mapping,
    orchestrator,
    planner,
    rag,
    report_generation,
    research,
    verification,
    web_scraping,
    web_search,
)
from app.core import llm_gateway, registry
from app.pipelines import CANONICAL_ORDER, default_pipeline
from app.workflows import graph


def _register_all_12():
    for mod in (
        orchestrator, planner, research, web_search, web_scraping,
        document_extraction, rag, esg_mapping, calculation, compliance,
        verification, report_generation,
    ):
        importlib.reload(mod)
    registry.sync_to_db()


def test_all_12_agents_registered_in_canonical_order():
    _register_all_12()
    assert len(CANONICAL_ORDER) == 12
    assert default_pipeline() == CANONICAL_ORDER
    rows = db.query("SELECT name FROM agents")
    assert {r["name"] for r in rows} >= set(CANONICAL_ORDER)


def test_planner_and_report_numeric_guardrail(tmp_path, monkeypatch):
    _register_all_12()
    monkeypatch.setattr(config, "UPLOAD_DIR", str(tmp_path / "uploads"))

    class FakeGateway:
        def __init__(self, bad_number=False):
            self.bad_number = bad_number

        def complete_json(self, prompt, schema, system="", max_tokens=2048):
            return planner.PlanSchema(
                tasks=[planner.PlanTask(step=1, agent="document_extraction", action="Parse PDF", rationale="Extract metrics")]
            )

        def complete(self, prompt, system="", max_tokens=1024):
            if self.bad_number:
                return "Scope 2 emissions were 99999.0 tCO2e in FY2024-25."
            return "Scope 2 emissions were 71.6 tCO2e across 0 answered questions."

    # Seed a calculation of 71.6 tCO2e
    rid = graph.start_workflow("Generate ESG report", ["orchestrator", "planner", "report_generation"])
    db.execute(
        "INSERT INTO calculations(run_id,name,inputs,formula,ef_id,ef_version,result,unit,at) VALUES(?,?,?,?,?,?,?,?,?)",
        (rid, "scope_2_location_based", "{}", "100 * 0.716", 1, "v19.0", 71.6, "tCO2e", db.now()),
    )

    # 1. Grounded narrative succeeds
    monkeypatch.setattr(llm_gateway, "gateway", FakeGateway(bad_number=False))
    graph.execute(rid)
    wf = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (rid,))
    assert wf["status"] == "completed"
    rpt = json.loads(wf["checkpoint"])["report"]
    assert Path(rpt["xlsx_path"]).exists()
    assert Path(rpt["summary_path"]).exists()

    # 2. Ungrounded number in narrative fails guardrail
    rid2 = graph.start_workflow("Bad report", ["report_generation"])
    db.execute(
        "INSERT INTO calculations(run_id,name,inputs,formula,ef_id,ef_version,result,unit,at) VALUES(?,?,?,?,?,?,?,?,?)",
        (rid2, "scope_2_location_based", "{}", "100 * 0.716", 1, "v19.0", 71.6, "tCO2e", db.now()),
    )
    monkeypatch.setattr(llm_gateway, "gateway", FakeGateway(bad_number=True))
    graph.execute(rid2)
    wf2 = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (rid2,))
    assert wf2["status"] == "failed"
    assert wf2["failed_node"] == "report_generation"
    assert "Ungrounded number" in wf2["error"]


def test_web_scraping_respects_robots_txt(monkeypatch):
    _register_all_12()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        if request.url.path == "/private/secret":
            return httpx.Response(200, text="<html><body>Secret</body></html>")
        return httpx.Response(200, text="<html><body><h1>Sustainability</h1><p>Scope 1: 500 tCO2e</p></body></html>")

    transport = httpx.MockTransport(handler)
    orig_client = httpx.Client

    class PatchedClient(orig_client):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = transport
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", PatchedClient)

    rid = graph.start_workflow(
        "Scrape ESG page",
        ["web_search", "web_scraping"],
        {"urls": ["https://example.com/private/secret", "https://example.com/sustainability"], "scrape_delay_s": 0},
    )
    graph.execute(rid)
    wf = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (rid,))
    assert wf["status"] == "completed"
    sources = db.query("SELECT * FROM web_sources WHERE run_id=? ORDER BY id", (rid,))
    assert len(sources) == 2
    assert sources[0]["robots_ok"] == 0
    assert sources[1]["robots_ok"] == 1 and sources[1]["http_status"] == 200
