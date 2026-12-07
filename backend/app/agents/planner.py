"""Planner Agent: turns the ESG objective into an ordered structured JSON task plan via LLMGateway."""
from typing import ClassVar
from pydantic import BaseModel, ConfigDict, Field
from ..core import llm_gateway
from ..core.base_agent import BaseAgent
from ..core.registry import register
from ..core.tracing import traced_tool


class PlanTask(BaseModel):
    step: int
    agent: str
    action: str
    rationale: str = ""


class PlanSchema(BaseModel):
    tasks: list[PlanTask]


class PlannerIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    objective: str
    params: dict = Field(default_factory=dict)


class PlannerOut(BaseModel):
    plan: list[dict]


@register
class PlannerAgent(BaseAgent):
    name: ClassVar[str] = "planner"
    description: ClassVar[str] = "Turns an ESG objective into an ordered structured JSON task list."
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = PlannerIn
    output_schema: ClassVar[type[BaseModel]] = PlannerOut
    tools: ClassVar[list[str]] = ["llm_create_plan"]

    def run(self, inputs: PlannerIn, state: dict) -> dict:
        prompt = (
            f"ESG Objective: {inputs.objective}\n"
            f"Company: {state.get('company', '')}, Period: {state.get('period', '')}, Framework: {state.get('framework', 'BRSR')}\n"
            "Create an ordered task plan covering: research, web_search, web_scraping, document_extraction, "
            "rag, esg_mapping, calculation, compliance, verification, report_generation."
        )
        with traced_tool("llm_create_plan", objective=inputs.objective):
            res = llm_gateway.gateway.complete_json(
                prompt,
                PlanSchema,
                system="You are an ESG workflow planner. Return structured JSON tasks only.",
            )
        return {"plan": [t.model_dump() for t in res.tasks]}
