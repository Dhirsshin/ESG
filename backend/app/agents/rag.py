"""RAG Agent: deduplicates indexed chunks and runs hybrid retrieval (BM25 + TF-IDF + RRF)."""
from typing import ClassVar
from pydantic import BaseModel, ConfigDict, Field
from ..core.base_agent import BaseAgent
from ..core.registry import register
from ..core.tracing import traced_tool
from ..rag.retriever import deduplicate_chunks, hybrid_search

DEFAULT_ESG_QUERIES = [
    "Scope 1 direct GHG emissions tCO2e",
    "Scope 2 indirect electricity GHG emissions tCO2e",
    "Scope 3 value chain GHG emissions",
    "Total electricity and renewable energy consumption MWh GJ",
    "Total water withdrawal consumption and discharge KL",
    "Hazardous and non-hazardous waste generated MT",
    "Safety LTIFR lost time injury fatalities",
    "Women workforce diversity and governance",
]


class RAGIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    params: dict = Field(default_factory=dict)


class RAGOut(BaseModel):
    evidence: list[dict]
    chunks_indexed: int
    dup_groups_found: int


@register
class RAGAgent(BaseAgent):
    name: ClassVar[str] = "rag"
    description: ClassVar[str] = (
        "Deduplicates chunks (exact + near-duplicate) and performs hybrid BM25 + semantic "
        "retrieval with RRF, metadata filters, and primary/secondary source ranking."
    )
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = RAGIn
    output_schema: ClassVar[type[BaseModel]] = RAGOut
    tools: ClassVar[list[str]] = ["deduplicate_chunks", "hybrid_search"]

    def run(self, inputs: RAGIn, state: dict) -> dict:
        params = inputs.params or {}
        with traced_tool("deduplicate_chunks"):
            stats = deduplicate_chunks()

        queries = params.get("queries") or state.get("queries") or DEFAULT_ESG_QUERIES
        period = params.get("period") or state.get("period")
        company = params.get("company") or state.get("company")
        facility = params.get("facility")
        top_k = int(params.get("top_k", 5))

        collected: list[dict] = []
        seen_chunk_ids: set[int] = set()

        for q in queries:
            with traced_tool("hybrid_search", query=q, period=period, company=company, facility=facility, top_k=top_k):
                hits = hybrid_search(q, top_k=top_k, period=period, company=company, facility=facility)
            for h in hits:
                if h["chunk_id"] not in seen_chunk_ids:
                    seen_chunk_ids.add(h["chunk_id"])
                    h["matched_query"] = q
                    collected.append(h)

        return {
            "evidence": collected,
            "chunks_indexed": stats["chunks"],
            "dup_groups_found": stats["dup_groups"],
        }
