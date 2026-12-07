"""Canonical order of the 12 agents. Only agents that are registered are used, so the
pipeline grows as you implement more of them."""
from .core import registry

CANONICAL_ORDER = [
    "orchestrator", "planner", "research", "web_search", "web_scraping", "document_extraction",
    "rag", "esg_mapping", "calculation", "compliance", "verification", "report_generation",
]


def default_pipeline() -> list[str]:
    return [n for n in CANONICAL_ORDER if n in registry.REGISTRY]
