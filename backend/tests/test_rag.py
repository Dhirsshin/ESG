from fastapi.testclient import TestClient

from app import db
from app.agents.rag import RAGAgent
from app.core import registry
from app.ingestion.chunker import chunk_and_store
from app.ingestion.parsers import ParsedBlock
from app.main import app
from app.rag.retriever import deduplicate_chunks, hybrid_search
from app.workflows import graph


def _seed_doc(filename: str, company: str, period: str, source_type: str, blocks: list[ParsedBlock]) -> int:
    did = db.execute(
        "INSERT INTO documents(filename,hash,type,source_type,company,period,path,uploaded_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (filename, f"hash_{filename}", "pdf", source_type, company, period, f"/tmp/{filename}", db.now()),
    )
    chunk_and_store(did, blocks, default_period=period)
    return did


def test_rag_dedupe_filters_and_primary_ranking():
    _seed_doc(
        "secondary_news.pdf",
        "Acme Corp",
        "FY2024-25",
        "secondary",
        [
            ParsedBlock(
                text="Acme Corp reported Scope 1 direct GHG emissions of 12,450 tCO2e in FY2024-25.",
                page_or_cell="p.1",
                meta={"facility": "Pune"},
            ),
        ],
    )
    _seed_doc(
        "primary_brsr.pdf",
        "Acme Corp",
        "FY2024-25",
        "primary",
        [
            ParsedBlock(
                text="Acme Corp reported Scope 1 direct GHG emissions of 12,450 tCO2e in FY2024-25!",
                page_or_cell="p.14",
                meta={"facility": "Pune"},
            ),
            ParsedBlock(
                text="Total water withdrawal at Chennai plant was 45,000 kL in FY2024-25.",
                page_or_cell="p.18",
                meta={"facility": "Chennai"},
            ),
        ],
    )
    _seed_doc(
        "old_brsr.pdf",
        "Acme Corp",
        "FY2022-23",
        "primary",
        [
            ParsedBlock(
                text="Scope 1 direct GHG emissions were 15,000 tCO2e in FY2022-23.",
                page_or_cell="p.10",
                meta={"facility": "Pune"},
            ),
        ],
    )

    stats = deduplicate_chunks(similarity_threshold=0.85)
    assert stats["chunks"] == 4
    assert stats["dup_groups"] == 3  # near-duplicate Scope 1 chunks merged into 1 group

    # Filter by period FY2024-25 -> should return 1 deduped group for Scope 1
    hits = hybrid_search("Scope 1 direct GHG emissions tCO2e", period="FY2024-25", company="Acme Corp")
    assert len(hits) >= 1
    top = hits[0]
    assert top["duplicate_count"] == 2  # both primary and secondary counted in one group
    assert top["period"] == "FY2024-25"

    # Filter by facility Chennai
    water_hits = hybrid_search("water withdrawal", facility="Chennai")
    assert len(water_hits) == 1
    assert "45,000 kL" in water_hits[0]["text"]


def test_rag_agent_in_workflow_and_api():
    registry.register(RAGAgent)
    registry.sync_to_db()
    _seed_doc(
        "brsr.pdf",
        "Beta Ltd",
        "FY2024-25",
        "primary",
        [ParsedBlock(text="Total electricity consumption was 8,200 MWh in FY2024-25.", page_or_cell="p.5")],
    )

    rid = graph.start_workflow("Retrieve electricity evidence", ["rag"], {"queries": ["electricity consumption MWh"]})
    graph.execute(rid)
    wf = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (rid,))
    assert wf["status"] == "completed"
    tcalls = db.query("SELECT tool FROM tool_calls WHERE run_id=?", (rid,))
    assert {t["tool"] for t in tcalls} >= {"deduplicate_chunks", "hybrid_search"}

    with TestClient(app) as client:
        res = client.get("/rag/search", params={"q": "electricity consumption", "company": "Beta Ltd"})
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 1
        assert data[0]["is_primary"] is True
