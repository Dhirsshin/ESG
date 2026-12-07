"""Document Extraction Agent: parses PDF/Excel/Word, chunks with hashes, extracts normalized ESG metrics."""
import hashlib
from pathlib import Path
from typing import ClassVar
from pydantic import BaseModel, ConfigDict, Field
from .. import db
from ..core.base_agent import BaseAgent
from ..core.registry import register
from ..core.tracing import traced_tool
from ..ingestion.chunker import chunk_and_store
from ..ingestion.metric_extractor import extract_metrics_from_blocks
from ..ingestion.parsers import parse_document


class DocExtractIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    params: dict = Field(default_factory=dict)


class DocExtractOut(BaseModel):
    documents: list[dict]
    metrics: list[dict]
    chunks_created: int


def register_document_file(
    path: Path,
    company: str = "",
    period: str = "",
    source_type: str = "primary",
    filename: str | None = None,
) -> dict:
    raw = path.read_bytes()
    fhash = hashlib.sha256(raw).hexdigest()
    existing = db.query_one("SELECT * FROM documents WHERE hash=?", (fhash,))
    if existing:
        return existing
    doc_type = path.suffix.lstrip(".").lower()
    did = db.execute(
        "INSERT INTO documents(filename,hash,type,source_type,company,period,path,uploaded_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (filename or path.name, fhash, doc_type, source_type, company, period, str(path), db.now()),
    )
    return db.query_one("SELECT * FROM documents WHERE id=?", (did,))


@register
class DocumentExtractionAgent(BaseAgent):
    name: ClassVar[str] = "document_extraction"
    description: ClassVar[str] = (
        "Parses PDF, Excel (hidden sheets, merged cells, formulas), and Word documents; "
        "chunks text with content hashes and extracts unit-normalized ESG metrics with source quotes."
    )
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = DocExtractIn
    output_schema: ClassVar[type[BaseModel]] = DocExtractOut
    tools: ClassVar[list[str]] = ["parse_document", "chunk_and_store", "extract_metrics"]

    def run(self, inputs: DocExtractIn, state: dict) -> dict:
        params = inputs.params or {}
        for fp in params.get("file_paths", []):
            p = Path(fp)
            if p.exists():
                register_document_file(
                    p,
                    company=params.get("company", state.get("company", "")),
                    period=params.get("period", state.get("period", "")),
                )

        doc_ids = params.get("doc_ids")
        if doc_ids:
            placeholders = ",".join("?" for _ in doc_ids)
            docs = db.query(f"SELECT * FROM documents WHERE id IN ({placeholders}) ORDER BY id", tuple(doc_ids))
        else:
            docs = db.query("SELECT * FROM documents ORDER BY id")

        all_metrics: list[dict] = []
        total_chunks = 0

        for doc in docs:
            doc_path = Path(doc["path"])
            if not doc_path.exists():
                continue

            with traced_tool("parse_document", doc_id=doc["id"], filename=doc["filename"], type=doc["type"]):
                blocks = parse_document(doc_path, doc["type"])

            existing_chunks = db.query("SELECT id FROM chunks WHERE doc_id=? LIMIT 1", (doc["id"],))
            if not existing_chunks:
                with traced_tool("chunk_and_store", doc_id=doc["id"], blocks=len(blocks)):
                    created = chunk_and_store(
                        doc["id"],
                        blocks,
                        default_period=doc.get("period") or "",
                        default_facility=params.get("facility", "consolidated"),
                    )
                    total_chunks += len(created)

            with traced_tool("extract_metrics", doc_id=doc["id"], blocks=len(blocks)):
                extracted = extract_metrics_from_blocks(
                    blocks,
                    doc_id=doc["id"],
                    run_id=inputs.run_id,
                    default_period=doc.get("period") or "",
                    default_facility=params.get("facility", "consolidated"),
                )
                for m in extracted:
                    mid = db.execute(
                        "INSERT INTO metrics(doc_id,run_id,name,value,unit,normalized_value,normalized_unit,"
                        "period,facility,boundary,actual_or_estimated,ref,quote_snippet,confidence) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            m["doc_id"], m["run_id"], m["name"], m["value"], m["unit"],
                            m["normalized_value"], m["normalized_unit"], m["period"],
                            m["facility"], m["boundary"], m["actual_or_estimated"],
                            m["ref"], m["quote_snippet"], m["confidence"],
                        ),
                    )
                    m["id"] = mid
                    all_metrics.append(m)

        return {
            "documents": docs,
            "metrics": all_metrics,
            "chunks_created": total_chunks,
        }
