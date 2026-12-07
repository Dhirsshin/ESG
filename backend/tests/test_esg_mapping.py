import json
from types import SimpleNamespace
import openpyxl
from fastapi.testclient import TestClient

from app import db
from app.agents.esg_mapping import DEFAULT_QUESTIONNAIRE, ESGMappingAgent, MappedAnswer
from app.core import llm_gateway, registry
from app.ingestion.chunker import chunk_and_store
from app.ingestion.parsers import ParsedBlock
from app.ingestion.questionnaire_parser import parse_questionnaire_file
from app.main import app
from app.workflows import graph


def test_brsr_core_36_questionnaire_exists_and_loads():
    parsed = parse_questionnaire_file(DEFAULT_QUESTIONNAIRE)
    assert len(parsed["questions"]) == 36
    assert parsed["framework"] == "BRSR"


def test_column_agnostic_excel_questionnaire_parser(tmp_path):
    p = tmp_path / "custom_q.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Code", "Pillar", "Disclosure Prompt", "UOM"])
    ws.append(["IND-1", "Environment", "Report total Scope 1 GHG emissions", "tCO2e"])
    ws.append(["IND-2", "Social", "Report LTIFR for permanent employees", "rate"])
    wb.save(p)

    parsed = parse_questionnaire_file(p, framework="GRI")
    assert len(parsed["questions"]) == 2
    assert parsed["questions"][0]["q_ref"] == "IND-1"
    assert parsed["questions"][0]["section"] == "Environment"
    assert "Scope 1" in parsed["questions"][0]["text"]
    assert parsed["questions"][0]["unit"] == "tCO2e"


def test_esg_mapping_citation_enforcement_and_lineage(tmp_path, monkeypatch):
    registry.register(ESGMappingAgent)
    registry.sync_to_db()

    # Create a small 3-question questionnaire
    qfile = tmp_path / "mini_q.json"
    qfile.write_text(
        json.dumps(
            {
                "name": "Mini ESG Q",
                "framework": "BRSR",
                "questions": [
                    {"q_ref": "Q1", "section": "Emissions", "expected_type": "number", "unit": "tCO2e", "text": "Total Scope 1 GHG emissions?"},
                    {"q_ref": "Q2", "section": "Water", "expected_type": "number", "unit": "kL", "text": "Total water withdrawal?"},
                    {"q_ref": "Q3", "section": "Governance", "expected_type": "number", "unit": "count", "text": "Number of cybersecurity data breaches?"},
                ],
            }
        ),
        encoding="utf-8",
    )

    did = db.execute(
        "INSERT INTO documents(filename,hash,type,source_type,company,period,path,uploaded_at) VALUES(?,?,?,?,?,?,?,?)",
        ("report.pdf", "h1", "pdf", "primary", "Acme", "FY2024-25", "/tmp/report.pdf", db.now()),
    )
    chunks = chunk_and_store(
        did,
        [
            ParsedBlock(text="Total Scope 1 GHG emissions were 12,450 tCO2e in FY2024-25.", page_or_cell="p.12"),
            ParsedBlock(text="Total water withdrawal across plants was 45,000 kL.", page_or_cell="p.18"),
        ],
        default_period="FY2024-25",
    )
    scope1_cid = chunks[0]["id"]

    class FakeGateway:
        def complete_json(self, prompt, schema, system="", max_tokens=2048):
            if "Q1" in prompt:
                return MappedAnswer(
                    value="12450",
                    unit="tCO2e",
                    confidence=0.95,
                    evidence_chunk_ids=[scope1_cid],
                    quote="Total Scope 1 GHG emissions were 12,450 tCO2e in FY2024-25.",
                )
            # Q2: simulate uncited hallucination -> rule layer must reject!
            return MappedAnswer(
                value="99999",
                unit="kL",
                confidence=0.8,
                evidence_chunk_ids=[],
                quote="",
            )

    monkeypatch.setattr(llm_gateway, "gateway", FakeGateway())

    rid = graph.start_workflow("Map mini questionnaire", ["esg_mapping"], {"questionnaire_path": str(qfile)})
    graph.execute(rid)
    wf = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (rid,))
    assert wf["status"] == "completed"

    qid = json.loads(wf["checkpoint"])["questionnaire_id"]
    with TestClient(app) as client:
        ans = client.get(f"/questionnaires/{qid}/answers", params={"run_id": rid}).json()
        by_ref = {a["q_ref"]: a for a in ans}
        assert by_ref["Q1"]["status"] == "answered"
        assert by_ref["Q1"]["value"] == "12450"
        assert len(by_ref["Q1"]["evidence"]) == 1

        # Q2 had uncited LLM output -> rejected by rule layer
        assert by_ref["Q2"]["status"] == "rejected_uncited"
        assert by_ref["Q2"]["value"] == "No evidence found"

        # Q3 had no retrieved evidence -> no_evidence without LLM guess
        assert by_ref["Q3"]["status"] == "no_evidence"
        assert by_ref["Q3"]["value"] == "No evidence found"

        lineage = client.get(f"/answers/{by_ref['Q1']['id']}/lineage").json()
        assert lineage["answer"]["q_ref"] == "Q1"
        assert lineage["agent_run"]["agent"] == "esg_mapping"
        assert lineage["evidence"][0]["filename"] == "report.pdf"
