"""Web Search Agent: discovers candidate sustainability URLs and records discovery timestamps."""
import re
from typing import ClassVar
from urllib.parse import quote_plus
import httpx
from pydantic import BaseModel, ConfigDict, Field
from .. import db
from ..core.base_agent import BaseAgent
from ..core.registry import register
from ..core.tracing import traced_tool


class WebSearchIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    web_queries: list[str] = Field(default_factory=list)
    params: dict = Field(default_factory=dict)


class WebSearchOut(BaseModel):
    candidate_urls: list[dict]


@register
class WebSearchAgent(BaseAgent):
    name: ClassVar[str] = "web_search"
    description: ClassVar[str] = "Finds candidate sustainability pages for queries/seed URLs and records URLs and dates."
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = WebSearchIn
    output_schema: ClassVar[type[BaseModel]] = WebSearchOut
    tools: ClassVar[list[str]] = ["search_sustainability_urls"]

    def run(self, inputs: WebSearchIn, state: dict) -> dict:
        params = inputs.params or {}
        candidates: list[dict] = []
        seen: set[str] = set()

        for u in params.get("urls", []):
            if u not in seen:
                seen.add(u)
                candidates.append({"url": u, "query": "seed_url", "discovered_at": db.now()})

        queries = inputs.web_queries or params.get("web_queries") or []
        for q in queries:
            with traced_tool("search_sustainability_urls", query=q):
                try:
                    resp = httpx.get(
                        f"https://html.duckduckgo.com/html/?q={quote_plus(q)}",
                        timeout=15,
                        headers={"User-Agent": "ESG-Intelligence-Bot/1.0"},
                        follow_redirects=True,
                    )
                    links = re.findall(r'class="result__a"[^>]*href="(https?://[^"]+)"', resp.text)
                    for u in links[:5]:
                        if u not in seen:
                            seen.add(u)
                            candidates.append({"url": u, "query": q, "discovered_at": db.now()})
                except Exception as e:
                    db.audit(inputs.run_id, "web_search", q, "search_error", self.name, {"error": repr(e)})

        return {"candidate_urls": candidates}
