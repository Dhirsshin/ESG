"""Document chunker with content hashing and exact duplicate group tagging."""
import hashlib
import json
import re
from .. import db
from .parsers import ParsedBlock


def _norm_hash(text: str) -> str:
    norm = re.sub(r"\s+", " ", text.strip().lower())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def split_text(text: str, max_chars: int = 1000, overlap: int = 150) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    out: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + max_chars)
        out.append(text[start:end])
        if end == len(text):
            break
        start = max(0, end - overlap)
    return out


def chunk_and_store(
    doc_id: int,
    blocks: list[ParsedBlock],
    default_period: str = "",
    default_facility: str = "consolidated",
    max_chars: int = 1000,
    overlap: int = 150,
) -> list[dict]:
    created: list[dict] = []
    for block in blocks:
        for piece in split_text(block.text, max_chars=max_chars, overlap=overlap):
            chash = _norm_hash(piece)
            existing = db.query_one("SELECT dup_group FROM chunks WHERE content_hash=? LIMIT 1", (chash,))
            dup_group = existing["dup_group"] if existing else chash[:16]
            cid = db.execute(
                "INSERT INTO chunks(doc_id,text,page_or_cell,facility,period,content_hash,dup_group,meta) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    doc_id,
                    piece,
                    block.page_or_cell,
                    block.meta.get("facility", default_facility),
                    block.meta.get("period", default_period),
                    chash,
                    dup_group,
                    json.dumps(block.meta, default=str),
                ),
            )
            created.append(
                {
                    "id": cid,
                    "doc_id": doc_id,
                    "text": piece,
                    "page_or_cell": block.page_or_cell,
                    "facility": block.meta.get("facility", default_facility),
                    "period": block.meta.get("period", default_period),
                    "content_hash": chash,
                    "dup_group": dup_group,
                }
            )
    return created
