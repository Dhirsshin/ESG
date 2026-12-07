"""Report Generation Agent: filled Excel questionnaire + Jinja2 summary report with numeric guardrail."""
import json
import re
from pathlib import Path
from typing import ClassVar
import openpyxl
from jinja2 import Template
from pydantic import BaseModel, ConfigDict, Field
from .. import config, db
from ..core import llm_gateway
from ..core.base_agent import BaseAgent
from ..core.registry import register
from ..core.tracing import traced_tool

REPORT_TEMPLATE = Template(
    "# ESG Sustainability Intelligence Report\n\n"
    "- **Run ID:** {{ run_id }}\n"
    "- **Company:** {{ company or 'N/A' }}\n"
    "- **Period:** {{ period or 'N/A' }}\n"
    "- **Framework:** {{ framework or 'BRSR' }}\n\n"
    "## Executive Summary\n\n{{ narrative }}\n\n"
    "## Deterministic Calculations ({{ calculations|length }})\n"
    "{% for c in calculations %}- **{{ c.name }}**: {{ c.result }} {{ c.unit }} (`{{ c.formula }}`, EF v{{ c.ef_version }})\n{% endfor %}\n"
    "## Compliance Findings ({{ findings|length }})\n"
    "{% for f in findings %}- **{{ f.requirement_id }}**: {{ f.status }} — {{ f.reason }}\n{% endfor %}\n"
    "## Questionnaire Answers ({{ answers|length }})\n"
    "{% for a in answers %}- **{{ a.q_ref }}**: {{ a.value }} {{ a.unit }} [{{ a.status }}]\n{% endfor %}\n"
)


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    params: dict = Field(default_factory=dict)


class ReportOut(BaseModel):
    report: dict


def _extract_numbers(text: str) -> list[float]:
    nums: list[float] = []
    for m in re.finditer(r"(?<![A-Za-z0-9_])(\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+\.\d+|\d+)(?![A-Za-z0-9_])", text):
        try:
            nums.append(float(m.group(1).replace(",", "")))
        except ValueError:
            pass
    return nums


def verify_narrative_numbers(narrative: str, allowed_values: set[float]) -> None:
    """Fail if LLM-written narrative contains any quantitative number not grounded in DB values."""
    for num in _extract_numbers(narrative):
        # Allow standard calendar/FY years (2015..2030) and small structural numbers (1, 2, 3 for Scope 1/2/3)
        if num in (1.0, 2.0, 3.0) or (2015 <= num <= 2030 and num.is_integer()):
            continue
        if not any(abs(num - a) <= max(1e-4, 0.005 * abs(a)) for a in allowed_values):
            raise ValueError(f"Ungrounded number {num} in LLM-generated report narrative")


@register
class ReportGenerationAgent(BaseAgent):
    name: ClassVar[str] = "report_generation"
    description: ClassVar[str] = (
        "Generates filled Excel questionnaire and Jinja2 summary report; enforces numeric guardrail "
        "so every number in LLM narrative matches stored calculations or metrics."
    )
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = ReportIn
    output_schema: ClassVar[type[BaseModel]] = ReportOut
    tools: ClassVar[list[str]] = ["export_excel_questionnaire", "llm_write_narrative", "verify_narrative_numbers"]

    def run(self, inputs: ReportIn, state: dict) -> dict:
        calcs = db.query("SELECT * FROM calculations WHERE run_id=? ORDER BY id", (inputs.run_id,))
        metrics = db.query("SELECT * FROM metrics WHERE run_id=? ORDER BY id", (inputs.run_id,))
        findings = db.query("SELECT * FROM compliance_findings WHERE run_id=? ORDER BY id", (inputs.run_id,))
        answers = db.query(
            "SELECT a.*, q.q_ref, q.text AS question_text, q.section "
            "FROM answers a JOIN questions q ON q.id=a.question_id WHERE a.run_id=? ORDER BY q.id",
            (inputs.run_id,),
        )

        reports_dir = Path(config.UPLOAD_DIR).parent / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        xlsx_path = reports_dir / f"{inputs.run_id}_questionnaire.xlsx"
        md_path = reports_dir / f"{inputs.run_id}_summary.md"

        with traced_tool("export_excel_questionnaire", path=str(xlsx_path), answers=len(answers)):
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Auto-Filled Questionnaire"
            ws.append(["Ref", "Section", "Question", "Answer", "Unit", "Status", "Confidence"])
            for a in answers:
                ws.append([a["q_ref"], a["section"], a["question_text"], a["value"], a["unit"], a["status"], a["confidence"]])
            wb.save(xlsx_path)

        allowed: set[float] = set()
        for c in calcs:
            allowed.add(float(c["result"]))
        for m in metrics:
            allowed.add(float(m["value"]))
            allowed.add(float(m["normalized_value"]))
        for a in answers:
            for n in _extract_numbers(str(a["value"])):
                allowed.add(n)

        summary_facts = {
            "calculations": [{"name": c["name"], "result": c["result"], "unit": c["unit"]} for c in calcs],
            "compliance_counts": {
                s: sum(1 for f in findings if f["status"] == s)
                for s in ("Compliant", "Non-compliant", "Disclosure missing", "Not applicable")
            },
            "answered_count": sum(1 for a in answers if a["status"] == "answered"),
            "total_questions": len(answers),
        }
        allowed.update(float(v) for v in summary_facts["compliance_counts"].values())
        allowed.add(float(summary_facts["answered_count"]))
        allowed.add(float(summary_facts["total_questions"]))

        with traced_tool("llm_write_narrative", run_id=inputs.run_id):
            narrative = llm_gateway.gateway.complete(
                "Write a concise 3-sentence ESG executive summary using ONLY these verified figures "
                "(do not invent or round any new numbers):\n" + json.dumps(summary_facts),
                system="You are an ESG reporting analyst. Cite only exact numbers from the provided JSON.",
                max_tokens=400,
            )

        with traced_tool("verify_narrative_numbers"):
            verify_narrative_numbers(narrative, allowed)

        rendered = REPORT_TEMPLATE.render(
            run_id=inputs.run_id,
            company=state.get("company", ""),
            period=state.get("period", ""),
            framework=state.get("framework", "BRSR"),
            narrative=narrative,
            calculations=calcs,
            findings=findings,
            answers=answers,
        )
        md_path.write_text(rendered, encoding="utf-8")

        return {
            "report": {
                "xlsx_path": str(xlsx_path),
                "summary_path": str(md_path),
                "narrative": narrative,
                "calculations_count": len(calcs),
                "findings_count": len(findings),
                "answers_count": len(answers),
            }
        }
