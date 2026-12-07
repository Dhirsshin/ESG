"""Hybrid RAG: BM25 + TF-IDF cosine similarity merged via Reciprocal Rank Fusion (RRF),
with period/company/facility filtering, primary/secondary tagging, and near-duplicate grouping."""
import re
from typing import Any
import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from .. import db

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def deduplicate_chunks(similarity_threshold: float = 0.85) -> dict[str, int]:
    """Group exact and near-duplicate chunks under a shared dup_group in SQLite."""
    rows = db.query("SELECT id, text, content_hash, dup_group FROM chunks ORDER BY id")
    if not rows:
        return {"chunks": 0, "dup_groups": 0}

    token_sets = [set(_tokenize(r["text"])) for r in rows]
    groups: list[tuple[int, set[str], str]] = []  # (rep_idx, tokens, dup_group)

    for idx, row in enumerate(rows):
        tset = token_sets[idx]
        assigned = row["dup_group"] or row["content_hash"][:16]
        matched_group = None

        for _, g_tokens, g_id in groups:
            if _jaccard(tset, g_tokens) >= similarity_threshold:
                matched_group = g_id
                break

        if matched_group is not None:
            if row["dup_group"] != matched_group:
                db.execute("UPDATE chunks SET dup_group=? WHERE id=?", (matched_group, row["id"]))
        else:
            groups.append((idx, tset, assigned))
            if row["dup_group"] != assigned:
                db.execute("UPDATE chunks SET dup_group=? WHERE id=?", (assigned, row["id"]))

    return {"chunks": len(rows), "dup_groups": len(groups)}


def hybrid_search(
    query: str,
    top_k: int = 8,
    period: str | None = None,
    company: str | None = None,
    facility: str | None = None,
    source_type: str | None = None,
    dedupe: bool = True,
    rrf_k: int = 60,
) -> list[dict[str, Any]]:
    """Run BM25 + TF-IDF semantic search, fuse with RRF, filter metadata, and dedupe by dup_group."""
    sql = (
        "SELECT c.id, c.doc_id, c.text, c.page_or_cell, c.facility, c.period, "
        "c.content_hash, c.dup_group, d.filename, d.company, d.source_type, d.period AS doc_period "
        "FROM chunks c JOIN documents d ON d.id = c.doc_id WHERE 1=1"
    )
    params: list[Any] = []
    if period:
        sql += " AND (LOWER(c.period)=LOWER(?) OR LOWER(d.period)=LOWER(?))"
        params.extend([period, period])
    if company:
        sql += " AND LOWER(d.company)=LOWER(?)"
        params.append(company)
    if facility:
        sql += " AND LOWER(c.facility)=LOWER(?)"
        params.append(facility)
    if source_type:
        sql += " AND LOWER(d.source_type)=LOWER(?)"
        params.append(source_type)

    rows = db.query(sql, tuple(params))
    if not rows:
        return []

    corpus_texts = [r["text"] for r in rows]
    tokenized_corpus = [_tokenize(t) for t in corpus_texts]
    q_tokens = _tokenize(query)

    # 1. BM25 ranking
    bm25 = BM25Okapi(tokenized_corpus)
    bm25_scores = bm25.get_scores(q_tokens) if q_tokens else np.zeros(len(rows))
    bm25_order = np.argsort(-bm25_scores)
    bm25_rank = {int(idx): rank + 1 for rank, idx in enumerate(bm25_order)}

    # 2. TF-IDF cosine similarity ranking
    vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
    tfidf_matrix = vec.fit_transform(corpus_texts)
    q_vec = vec.transform([query])
    cos_scores = cosine_similarity(q_vec, tfidf_matrix).flatten()
    vec_order = np.argsort(-cos_scores)
    vec_rank = {int(idx): rank + 1 for rank, idx in enumerate(vec_order)}

    # 3. Reciprocal Rank Fusion + primary source preference
    scored: list[tuple[float, int]] = []
    for idx, r in enumerate(rows):
        # Skip completely irrelevant chunks if both scores are 0
        if bm25_scores[idx] <= 0 and cos_scores[idx] <= 0:
            continue
        rrf = (1.0 / (rrf_k + bm25_rank[idx])) + (1.0 / (rrf_k + vec_rank[idx]))
        is_primary = (r.get("source_type") or "primary").lower() == "primary"
        if is_primary:
            rrf *= 1.15
        scored.append((rrf, idx))

    scored.sort(key=lambda x: x[0], reverse=True)

    results: list[dict[str, Any]] = []
    seen_groups: dict[str, dict[str, Any]] = {}

    for score, idx in scored:
        r = rows[idx]
        dgrp = r.get("dup_group") or r["content_hash"][:16]
        is_primary = (r.get("source_type") or "primary").lower() == "primary"
        if dedupe and dgrp in seen_groups:
            seen_groups[dgrp]["duplicate_count"] += 1
            continue

        item = {
            "chunk_id": r["id"],
            "doc_id": r["doc_id"],
            "filename": r["filename"],
            "company": r["company"],
            "period": r["period"] or r["doc_period"],
            "facility": r["facility"],
            "page_or_cell": r["page_or_cell"],
            "text": r["text"],
            "dup_group": dgrp,
            "is_primary": is_primary,
            "source_type": "primary" if is_primary else "secondary",
            "duplicate_count": 1,
            "rrf_score": round(float(score), 6),
            "bm25_score": round(float(bm25_scores[idx]), 4),
            "semantic_score": round(float(cos_scores[idx]), 4),
        }
        if dedupe:
            seen_groups[dgrp] = item
        results.append(item)
        if len(results) >= top_k:
            break

    return results
