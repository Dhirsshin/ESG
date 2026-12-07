"""YAML-driven compliance engine: Applicability -> Materiality -> Evidence/Threshold."""
from pathlib import Path
from typing import Any
import yaml

DEFAULT_FRAMEWORK_YAML = Path(__file__).with_name("frameworks") / "brsr_subset.yaml"


def load_framework(path: Path | None = None) -> dict[str, Any]:
    p = path or DEFAULT_FRAMEWORK_YAML
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def evaluate_compliance(
    framework_data: dict[str, Any],
    metrics: list[dict],
    answers: list[dict],
    company_profile: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    profile = company_profile or {}
    is_listed = profile.get("listed", True)
    sector = (profile.get("sector") or "industrial").lower()
    immaterial = {t.lower() for t in profile.get("immaterial_topics", [])}

    metrics_by_name: dict[str, list[dict]] = {}
    for m in metrics:
        metrics_by_name.setdefault(m["name"], []).append(m)
    answers_by_ref = {a.get("q_ref"): a for a in answers if a.get("q_ref")}

    findings: list[dict[str, Any]] = []
    for req in framework_data.get("requirements", []):
        req_id = req["id"]
        app_cfg = req.get("applicability", {})
        mat_cfg = req.get("materiality", {})
        rule = req.get("rule", {})

        # 1. Applicability check
        if app_cfg.get("listed_only") and not is_listed:
            findings.append({
                "requirement_id": req_id,
                "status": "Not applicable",
                "reason": "Entity is not listed; BRSR listed-entity disclosure not applicable.",
                "evidence_ids": [],
            })
            continue
        if app_cfg.get("exclude_sectors") and sector in [s.lower() for s in app_cfg["exclude_sectors"]]:
            findings.append({
                "requirement_id": req_id,
                "status": "Not applicable",
                "reason": f"Sector '{sector}' is excluded from this requirement.",
                "evidence_ids": [],
            })
            continue
        if app_cfg.get("sectors") and sector not in [s.lower() for s in app_cfg["sectors"]]:
            findings.append({
                "requirement_id": req_id,
                "status": "Not applicable",
                "reason": f"Requirement applies only to sectors {app_cfg['sectors']}, not '{sector}'.",
                "evidence_ids": [],
            })
            continue

        # 2. Materiality check
        if req_id.lower() in immaterial or (req.get("metric", "").lower() in immaterial) or not mat_cfg.get("default", True):
            findings.append({
                "requirement_id": req_id,
                "status": "Not applicable",
                "reason": "Topic assessed as not material for this entity.",
                "evidence_ids": [],
            })
            continue

        # 3. Evidence & threshold check
        m_list = metrics_by_name.get(req.get("metric", ""), [])
        ans = answers_by_ref.get(req.get("q_ref"))
        ev_ids = [m["id"] for m in m_list if m.get("id") is not None]

        has_ans = ans is not None and ans.get("status") == "answered" and ans.get("value") not in (None, "", "No evidence found")
        if not m_list and not has_ans:
            findings.append({
                "requirement_id": req_id,
                "status": "Disclosure missing",
                "reason": "Applicable and material, but no supporting metric or cited answer was found.",
                "evidence_ids": [],
            })
            continue

        # Check numeric threshold rules
        val: float | None = None
        if m_list:
            val = float(m_list[0].get("normalized_value", m_list[0].get("value", 0)))
        elif has_ans:
            try:
                val = float(str(ans["value"]).replace(",", ""))
            except ValueError:
                val = None

        if val is not None:
            if "min_value" in rule and val < float(rule["min_value"]):
                findings.append({
                    "requirement_id": req_id,
                    "status": "Non-compliant",
                    "reason": f"Reported value {val} is below required minimum {rule['min_value']}.",
                    "evidence_ids": ev_ids,
                })
                continue
            if "max_value" in rule and val > float(rule["max_value"]):
                findings.append({
                    "requirement_id": req_id,
                    "status": "Non-compliant",
                    "reason": f"Reported value {val} exceeds compliance limit {rule['max_value']}.",
                    "evidence_ids": ev_ids,
                })
                continue

        findings.append({
            "requirement_id": req_id,
            "status": "Compliant",
            "reason": "Applicable, material, and supported by verified evidence within thresholds.",
            "evidence_ids": ev_ids,
        })

    return findings
