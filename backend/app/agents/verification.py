"""Verification Agent: detects conflicts, verifies citations, runs sanity checks, and pauses for approval."""
import json
import re
from collections import defaultdict
from typing import ClassVar
from pydantic import BaseModel, ConfigDict, Field
from .. import db
from ..core.base_agent import BaseAgent
from ..core.registry import register
from ..core.tracing import traced_tool


class VerifyIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    run_id: str
    params: dict = Field(default_factory=dict)


class VerifyOut(BaseModel):
    conflicts: list[dict]
    citation_issues: list[dict]
    sanity_issues: list[dict]
    paused: bool


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


@register
class VerificationAgent(BaseAgent):
    name: ClassVar[str] = "verification"
    description: ClassVar[str] = (
        "Detects metric conflicts across value, unit, boundary, and actual vs estimated; "
        "verifies citation existence and numeric sanity; creates conflicts and pauses for approval."
    )
    version: ClassVar[str] = "1.0"
    input_schema: ClassVar[type[BaseModel]] = VerifyIn
    output_schema: ClassVar[type[BaseModel]] = VerifyOut
    tools: ClassVar[list[str]] = ["detect_conflicts", "verify_citations", "sanity_checks"]

    def run(self, inputs: VerifyIn, state: dict) -> dict:
        metrics = state.get("metrics") or db.query("SELECT * FROM metrics WHERE run_id=?", (inputs.run_id,))
        tol = float((inputs.params or {}).get("value_tolerance", 0.05))
        conflicts_out: list[dict] = []

        # 1. Conflict detection grouped by (name, facility, period)
        with traced_tool("detect_conflicts", metrics_count=len(metrics), tolerance=tol):
            groups: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
            for m in metrics:
                key = (m["name"], m.get("facility") or "consolidated", m.get("period") or "")
                groups[key].append(m)

            for (mname, fac, per), items in groups.items():
                if len(items) < 2:
                    continue
                vals = [float(i.get("normalized_value", i["value"])) for i in items]
                max_v, min_v = max(vals), min(vals)
                rel_diff = (max_v - min_v) / max(abs(max_v), 1e-9)
                units = {i["unit"] for i in items}
                actuals = {i.get("actual_or_estimated", "actual") for i in items}
                boundaries = {i.get("boundary", "operational_control") for i in items}

                reasons: list[str] = []
                if rel_diff > tol:
                    reasons.append("value_mismatch")
                if len(units) > 1 and rel_diff > tol:
                    reasons.append("unit_mismatch")
                if len(actuals) > 1:
                    reasons.append("actual_vs_estimated")
                if len(boundaries) > 1:
                    reasons.append("boundary_mismatch")

                if reasons:
                    ctype = "+".join(reasons)
                    mkey = f"{mname}|{fac}|{per}"
                    cands = [
                        {
                            "metric_id": i.get("id"),
                            "doc_id": i.get("doc_id"),
                            "value": i["value"],
                            "unit": i["unit"],
                            "normalized_value": i.get("normalized_value"),
                            "normalized_unit": i.get("normalized_unit"),
                            "actual_or_estimated": i.get("actual_or_estimated"),
                            "boundary": i.get("boundary"),
                            "ref": i.get("ref"),
                            "quote_snippet": i.get("quote_snippet"),
                        }
                        for i in items
                    ]
                    cid = db.execute(
                        "INSERT INTO conflicts(run_id,metric_key,conflict_type,candidates,status) VALUES(?,?,?,?,?)",
                        (inputs.run_id, mkey, ctype, json.dumps(cands), "open"),
                    )
                    conflicts_out.append({
                        "id": cid,
                        "metric_key": mkey,
                        "conflict_type": ctype,
                        "candidates": cands,
                        "status": "open",
                    })
                    db.audit(inputs.run_id, "conflict", cid, "created", self.name, {"metric_key": mkey, "type": ctype})

        # Mark related answers as 'Needs review' if conflicts exist
        if conflicts_out:
            db.execute(
                "UPDATE answers SET status='Needs review' WHERE run_id=? AND status='answered'",
                (inputs.run_id,),
            )

        # 2. Citation existence check
        citation_issues: list[dict] = []
        with traced_tool("verify_citations", run_id=inputs.run_id):
            ev_rows = db.query(
                "SELECT e.id, e.answer_id, e.quote, c.text AS chunk_text, m.quote_snippet AS metric_quote "
                "FROM evidence e "
                "JOIN answers a ON a.id = e.answer_id "
                "LEFT JOIN chunks c ON c.id = e.chunk_id "
                "LEFT JOIN metrics m ON m.id = e.metric_id "
                "WHERE a.run_id=?",
                (inputs.run_id,),
            )
            for ev in ev_rows:
                q_norm = _norm(ev["quote"])
                if not q_norm:
                    citation_issues.append({"evidence_id": ev["id"], "reason": "Empty quote"})
                    continue
                src_text = _norm((ev["chunk_text"] or "") + " " + (ev["metric_quote"] or ""))
                probe = q_norm[:35]
                if probe not in src_text:
                    citation_issues.append({
                        "evidence_id": ev["id"],
                        "answer_id": ev["answer_id"],
                        "reason": "Cited quote not found at source location",
                    })

        # 3. Sanity checks
        sanity_issues: list[dict] = []
        with traced_tool("sanity_checks", metrics_count=len(metrics)):
            non_neg = {"scope_1_emissions", "scope_2_emissions", "electricity_consumption", "water_withdrawal", "fatalities"}
            for m in metrics:
                if m["name"] in non_neg and float(m.get("normalized_value", m["value"])) < 0:
                    sanity_issues.append({"metric_id": m.get("id"), "name": m["name"], "reason": "Negative value"})

        return {
            "conflicts": conflicts_out,
            "citation_issues": citation_issues,
            "sanity_issues": sanity_issues,
            "paused": len(conflicts_out) > 0,
        }
