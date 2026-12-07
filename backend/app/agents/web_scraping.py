"""Web Scraping Agent: robots.txt-aware, rate-limited httpx scraper with provenance tracking."""
import hashlib
import time
from typing import ClassVar
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser
import httpx
from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict, Field
from .. import db
from ..core.base_agent import BaseAgent
from ..core.registry import register
from ..core.tracing import traced_tool
from ..ingestion.chunker import chunk_and_store
from ..ingestion.parsers import ParsedBlock

USER_AGENT = "ESG-Intelligence-Bot/1.0"


class WebScrapeIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    candidate_urls: list[dict] = Field(default_factory=list)
    params: dict = Field(default_factory=dict)


class WebScrapeOut(BaseModel):
    scraped_sources: list[dict]


def check_robots(url: str, client: httpx.Client) -> bool:
    parsed = urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    rp = RobotFileParser()
    try:
        r = client.get(robots_url, timeout=10)
        if r.status_code == 200:
            rp.parse(r.text.splitlines())
            return rp.can_fetch(USER_AGENT, url)
    except Exception:
        pass
    return True


@register
class WebScrapingAgent(BaseAgent):
    name: ClassVar[str] = "web_scraping"
    description: ClassVar[str] = "Scrapes static sustainability pages with httpx while respecting robots.txt and rate limits."
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = WebScrapeIn
    output_schema: ClassVar[type[BaseModel]] = WebScrapeOut
    tools: ClassVar[list[str]] = ["check_robots", "scrape_url"]

    def run(self, inputs: WebScrapeIn, state: dict) -> dict:
        params = inputs.params or {}
        delay_s = float(params.get("scrape_delay_s", 0.5))
        urls = [c["url"] if isinstance(c, dict) else str(c) for c in (inputs.candidate_urls or [])]
        if not urls:
            return {"scraped_sources": []}

        scraped: list[dict] = []
        last_domain_hit: dict[str, float] = {}

        with httpx.Client(follow_redirects=True, timeout=20, headers={"User-Agent": USER_AGENT}) as client:
            for url in urls:
                domain = urlparse(url).netloc
                elapsed = time.monotonic() - last_domain_hit.get(domain, 0.0)
                if domain in last_domain_hit and elapsed < delay_s:
                    time.sleep(delay_s - elapsed)

                with traced_tool("check_robots", url=url):
                    allowed = check_robots(url, client)

                if not allowed:
                    db.execute(
                        "INSERT INTO web_sources(run_id,url,fetched_at,robots_ok,http_status,content_hash) VALUES(?,?,?,?,?,?)",
                        (inputs.run_id, url, db.now(), 0, 0, ""),
                    )
                    scraped.append({"url": url, "robots_ok": False, "http_status": 0})
                    continue

                with traced_tool("scrape_url", url=url):
                    last_domain_hit[domain] = time.monotonic()
                    resp = client.get(url)
                    chash = hashlib.sha256(resp.content).hexdigest()
                    db.execute(
                        "INSERT INTO web_sources(run_id,url,fetched_at,robots_ok,http_status,content_hash) VALUES(?,?,?,?,?,?)",
                        (inputs.run_id, url, db.now(), 1, resp.status_code, chash),
                    )
                    if resp.status_code == 200:
                        soup = BeautifulSoup(resp.text, "html.parser")
                        for tag in soup(["script", "style", "noscript"]):
                            tag.decompose()
                        text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
                        if text:
                            existing_doc = db.query_one("SELECT id FROM documents WHERE hash=?", (chash,))
                            if not existing_doc:
                                did = db.execute(
                                    "INSERT INTO documents(filename,hash,type,source_type,company,period,path,uploaded_at) "
                                    "VALUES(?,?,?,?,?,?,?,?)",
                                    (url[:120], chash, "html", "secondary", state.get("company", ""), state.get("period", ""), url, db.now()),
                                )
                                chunk_and_store(did, [ParsedBlock(text=text, page_or_cell=url)], default_period=state.get("period", ""))
                    scraped.append({"url": url, "robots_ok": True, "http_status": resp.status_code, "content_hash": chash})

        return {"scraped_sources": scraped}
