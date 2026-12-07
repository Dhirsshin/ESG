"""Import every agent module here so their @register decorators run."""
from .agents import (  # noqa: F401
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
