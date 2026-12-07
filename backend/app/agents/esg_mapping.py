"""ESG Mapping Agent: parses questionnaires (column-agnostic), retrieves evidence,
maps answers via LLMGateway, and enforces strict citation rules."""
import json
import re
from pathlib import Path
from typing import ClassVar
from pydantic import BaseModel, ConfigDict, Field
from .. import config, db
from ..core import llm_gateway
from ..core.base_agent import BaseAgent
from ..core.context import current
from ..core.registry import register
from ..core.tracing import traced_tool
from ..ingestion.questionnaire_parser import parse_questionnaire_file
from ..rag.retriever import hybrid_search

DEFAULT_QUESTIONNAIRE = config.ROOT / "data" / "questionnaires" / "brsr_core_36.json"


class MappedAnswer(BaseModel):
    value: str
    unit: str = ""
    confidence: float = Field(ge=0.0, le=1.0)
    evidence_chunk_ids: list[int] = Field(default_factory=list)
    metric_ids: list[int] = Field(default_factory=list)
    quote: str = ""


class ESGMapIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    questionnaire_id: int | None = None
    params: dict = Field(default_factory=dict)


class ESGMapOut(BaseModel):
    questionnaire_id: int
    answers: list[dict]


def load_or_create_questionnaire(path: Path | None = None, questionnaire_id: int | None = None) -> int:
    if questionnaire_id:
        existing = db.query_one("SELECT id FROM questionnaires WHERE id=?", (questionnaire_id,))
        if existing:
            return existing["id"]
    p = path or DEFAULT_QUESTIONNAIRE
    parsed = parse_questionnaire_file(p)
    existing = db.query_one("SELECT id FROM questionnaires WHERE name=?", (parsed["name"],))
    if existing:
        return existing["id"]
    qid = db.execute(
        "INSERT INTO questionnaires(name,framework,source_file) VALUES(?,?,?)",
        (parsed["name"], parsed["framework"], parsed["source_file"]),
    )
    for q in parsed["questions"]:
        db.execute(
            "INSERT INTO questions(questionnaire_id,q_ref,text,section,expected_type,unit) VALUES(?,?,?,?,?,?)",
            (qid, q["q_ref"], q["text"], q["section"], q["expected_type"], q["unit"]),
        )
    return qid


def _matching_metrics(question_text: str, run_id: str) -> list[dict]:
    tokens = [t for t in re.findall(r"[a-z0-9]+", question_text.lower()) if len(t) >= 4]
    rows = db.query("SELECT * FROM metrics WHERE run_id=? OR run_id IS NULL ORDER BY id DESC LIMIT 200", (run_id,))
    scored: list[tuple[int, dict]] = []
    for r in rows:
        hay = f"{r['name']} {r['quote_snippet']}".lower()
        hits = sum(1 for t in tokens if t in hay)
        if hits >= 2 or any(k in hay and k in question_text.lower() for k in ("scope 1", "scope 2", "scope 3", "ltifr", "water", "electricity", "waste")):
            scored.append((hits, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [r for _, r in scored[:5]]


@register
class ESGMappingAgent(BaseAgent):
    name: ClassVar[str] = "esg_mapping"
    description: ClassVar[str] = (
        "Parses ESG questionnaires without fixed column names, retrieves evidence per question, "
        "proposes answers constrained to retrieved evidence, and rejects uncited answers."
    )
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = ESGMapIn
    output_schema: ClassVar[type[BaseModel]] = ESGMapOut
    tools: ClassVar[list[str]] = ["parse_questionnaire", "retrieve_question_evidence", "llm_map_answer", "enforce_citations"]

    def run(self, inputs: ESGMapIn, state: dict) -> dict:
        params = inputs.params or {}
        qpath = Path(params["questionnaire_path"]) if params.get("questionnaire_path") else None
        with traced_tool("parse_questionnaire", questionnaire_id=inputs.questionnaire_id, path=str(qpath or DEFAULT_QUESTIONNAIRE)):
            qid = load_or_create_questionnaire(qpath, inputs.questionnaire_id or params.get("questionnaire_id"))

        questions = db.query("SELECT * FROM questions WHERE questionnaire_id=? ORDER BY id", (qid,))
        period = params.get("period") or state.get("period")
        company = params.get("company") or state.get("company")
        ctx = current.get() or {}
        agent_run_id = ctx.get("agent_run_id")

        answers_out: list[dict] = []
        for q in questions:
            with traced_tool("retrieve_question_evidence", q_ref=q["q_ref"]):
                chunks = hybrid_search(q["text"], top_k=4, period=period, company=company)
                metrics = _matching_metrics(q["text"], inputs.run_id)

            valid_cids = {c["chunk_id"] for c in chunks}
            valid_mids = {m["id"] for m in metrics}

            if not chunks and not metrics:
                aid = db.execute(
                    "INSERT INTO answers(run_id,question_id,value,unit,status,confidence,agent_run_id,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (inputs.run_id, q["id"], "No evidence found", q["unit"] or "", "no_evidence", 0.0, agent_run_id, db.now()),
                )
                answers_out.append({
                    "id": aid, "question_id": q["id"], "q_ref": q["q_ref"],
                    "value": "No evidence found", "unit": q["unit"] or "", "status": "no_evidence", "confidence": 0.0,
                })
                continue

            ev_lines = [
                f"[chunk:{c['chunk_id']} | {c['filename']} {c['page_or_cell']} | {c['source_type']}] {c['text'][:450]}"
                for c in chunks
            ]
            m_lines = [
                f"[metric:{m['id']} | {m['name']}={m['normalized_value']} {m['normalized_unit']} | ref={m['ref']}] {m['quote_snippet']}"
                for m in metrics
            ]
            prompt = (
                f"Question ({q['q_ref']}, section={q['section']}, expected_type={q['expected_type']}, expected_unit={q['unit']}):\n"
                f"{q['text']}\n\n"
                f"Retrieved Evidence:\n" + "\n".join(ev_lines + m_lines) + "\n\n"
                "Rules:\n"
                "1. Answer ONLY from the retrieved evidence above. Never guess or extrapolate.\n"
                "2. If the evidence does not answer the question, set value='No evidence found', confidence=0.0, and empty IDs.\n"
                "3. Otherwise cite exact chunk IDs in evidence_chunk_ids and/or metric IDs in metric_ids, plus an exact verbatim quote."
            )

            with traced_tool("llm_map_answer", q_ref=q["q_ref"]):
                proposal = llm_gateway.gateway.complete_json(
                    prompt,
                    MappedAnswer,
                    system="You are an ESG analyst. Return strict JSON grounded only in provided evidence.",
                )

            # Rule layer: enforce citation presence
            with traced_tool("enforce_citations", q_ref=q["q_ref"]):
                cited_cids = [cid for cid in proposal.evidence_chunk_ids if cid in valid_cids]
                cited_mids = [mid for mid in proposal.metric_ids if mid in valid_mids]
                is_missing = proposal.value.strip().lower() in ("no evidence found", "n/a", "not disclosed", "")
                if is_missing:
                    final_val, status, conf = "No evidence found", "no_evidence", 0.0
                elif not (cited_cids or cited_mids) or not proposal.quote.strip():
                    final_val, status, conf = "No evidence found", "rejected_uncited", 0.0
                else:
                    final_val, status, conf = proposal.value.strip(), "answered", float(proposal.confidence)

            aid = db.execute(
                "INSERT INTO answers(run_id,question_id,value,unit,status,confidence,agent_run_id,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (inputs.run_id, q["id"], final_val, proposal.unit or q["unit"] or "", status, conf, agent_run_id, db.now()),
            )
            if status == "answered":
                chunk_map = {c["chunk_id"]: c for c in chunks}
                metric_map = {m["id"]: m for m in metrics}
                for cid in cited_cids:
                    c = chunk_map[cid]
                    db.execute(
                        "INSERT INTO evidence(answer_id,chunk_id,metric_id,is_primary,dup_group,quote) VALUES(?,?,?,?,?,?)",
                        (aid, cid, None, 1 if c["is_primary"] else 0, c["dup_group"], proposal.quote.strip()),
                    )
                for mid in cited_mids:
                    m = metric_map[mid]
                    db.execute(
                        "INSERT INTO evidence(answer_id,chunk_id,metric_id,is_primary,dup_group,quote) VALUES(?,?,?,?,?,?)",
                        (aid, None, mid, 1, None, m["quote_snippet"] or proposal.quote.strip()),
                    )

            answers_out.append({
                "id": aid,
                "question_id": q["id"],
                "q_ref": q["q_ref"],
                "value": final_val,
                "unit": proposal.unit or q["unit"] or "",
                "status": status,
                "confidence": conf,
                "evidence_chunk_ids": cited_cids,
                "metric_ids": cited_mids,
            })

        return {"questionnaire_id": qid, "answers": answers_out}
