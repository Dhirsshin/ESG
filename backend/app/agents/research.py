"""Research Agent: decides what external sustainability evidence is needed and consolidates queries."""
from typing import ClassVar
from pydantic import BaseModel, ConfigDict, Field
from ..core import llm_gateway
from ..core.base_agent import BaseAgent
from ..core.registry import register
from ..core.tracing import traced_tool


class ResearchPlan(BaseModel):
    queries: list[str]
    rationale: str = ""


class ResearchIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    objective: str
    params: dict = Field(default_factory=dict)


class ResearchOut(BaseModel):
    web_queries: list[str]
    research_notes: str = ""


@register
class ResearchAgent(BaseAgent):
    name: ClassVar[str] = "research"
    description: ClassVar[str] = "Decides what external ESG evidence is needed and generates search queries."
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = ResearchIn
    output_schema: ClassVar[type[BaseModel]] = ResearchOut
    tools: ClassVar[list[str]] = ["llm_plan_research"]

    def run(self, inputs: ResearchIn, state: dict) -> dict:
        params = inputs.params or {}
        if params.get("web_queries"):
            return {"web_queries": list(params["web_queries"]), "research_notes": "Using user-specified web queries."}
        if not params.get("enable_web_research", False):
            return {"web_queries": [], "research_notes": "External web research disabled for this run."}

        prompt = (
            f"Objective: {inputs.objective}\n"
            f"Company: {state.get('company', '')}, Period: {state.get('period', '')}\n"
            "List 2-4 focused web search queries to find official BRSR / ESG / sustainability disclosures."
        )
        with traced_tool("llm_plan_research", company=state.get("company", "")):
            plan = llm_gateway.gateway.complete_json(prompt, ResearchPlan)
        return {"web_queries": plan.queries, "research_notes": plan.rationale}
