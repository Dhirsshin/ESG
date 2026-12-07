"""Orchestrator Agent: initializes workflow context, dispatches tasks, writes audit entries."""
from typing import ClassVar
from pydantic import BaseModel, ConfigDict, Field
from .. import db
from ..core.base_agent import BaseAgent
from ..core.registry import register
from ..core.tracing import traced_tool


class OrchIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    objective: str
    params: dict = Field(default_factory=dict)


class OrchOut(BaseModel):
    company: str
    period: str
    framework: str


@register
class OrchestratorAgent(BaseAgent):
    name: ClassVar[str] = "orchestrator"
    description: ClassVar[str] = (
        "Dispatches the ESG workflow, normalizes run parameters (company, period, framework), "
        "writes audit entries, and coordinates pause/resume."
    )
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = OrchIn
    output_schema: ClassVar[type[BaseModel]] = OrchOut
    tools: ClassVar[list[str]] = ["dispatch_workflow"]

    def run(self, inputs: OrchIn, state: dict) -> dict:
        params = inputs.params or {}
        company = str(params.get("company") or state.get("company") or "")
        period = str(params.get("period") or state.get("period") or "FY2024-25")
        framework = str(params.get("framework") or state.get("framework") or "BRSR")

        with traced_tool("dispatch_workflow", company=company, period=period, framework=framework):
            db.audit(
                inputs.run_id,
                "orchestrator",
                inputs.run_id,
                "dispatched",
                self.name,
                {"objective": inputs.objective, "company": company, "period": period, "framework": framework},
            )

        return {"company": company, "period": period, "framework": framework}
