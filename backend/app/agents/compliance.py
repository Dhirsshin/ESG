"""Compliance Agent: evaluates applicability -> materiality -> evidence against YAML frameworks."""
import json
from pathlib import Path
from typing import ClassVar
from pydantic import BaseModel, ConfigDict, Field
from .. import db
from ..compliance.engine import evaluate_compliance, load_framework
from ..core.base_agent import BaseAgent
from ..core.registry import register
from ..core.tracing import traced_tool


class ComplianceIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    params: dict = Field(default_factory=dict)


class ComplianceOut(BaseModel):
    compliance_findings: list[dict]


@register
class ComplianceAgent(BaseAgent):
    name: ClassVar[str] = "compliance"
    description: ClassVar[str] = (
        "Evaluates ESG metrics and mapped answers against YAML compliance frameworks "
        "(applicability -> materiality -> evidence) distinguishing Disclosure missing from Non-compliant."
    )
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = ComplianceIn
    output_schema: ClassVar[type[BaseModel]] = ComplianceOut
    tools: ClassVar[list[str]] = ["load_framework", "evaluate_compliance"]

    def run(self, inputs: ComplianceIn, state: dict) -> dict:
        params = inputs.params or {}
        fw_path = Path(params["framework_yaml"]) if params.get("framework_yaml") else None
        with traced_tool("load_framework", path=str(fw_path or "default")):
            fw = load_framework(fw_path)

        metrics = state.get("metrics") or db.query("SELECT * FROM metrics WHERE run_id=?", (inputs.run_id,))
        answers = state.get("answers") or db.query(
            "SELECT a.*, q.q_ref FROM answers a JOIN questions q ON q.id=a.question_id WHERE a.run_id=?",
            (inputs.run_id,),
        )
        profile = params.get("company_profile") or {}

        with traced_tool("evaluate_compliance", framework=fw.get("framework"), requirements=len(fw.get("requirements", []))):
            findings = evaluate_compliance(fw, metrics, answers, company_profile=profile)

        for f in findings:
            fid = db.execute(
                "INSERT INTO compliance_findings(run_id,requirement_id,status,reason,evidence_ids) VALUES(?,?,?,?,?)",
                (inputs.run_id, f["requirement_id"], f["status"], f["reason"], json.dumps(f["evidence_ids"])),
            )
            f["id"] = fid

        return {"compliance_findings": findings}
