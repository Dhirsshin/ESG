"""Evaluation harness: computes extraction accuracy, auto-fill accuracy,
evidence coverage, and validation pass rate on data/ground_truth.json."""
import json
import sys
import tempfile
from pathlib import Path
import openpyxl
from docx import Document

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import agents_loader, config, db  # noqa: E402
from app.core import registry  # noqa: E402
from app.rag.retriever import hybrid_search  # noqa: E402
from app.workflows import graph  # noqa: E402


def _build_eval_corpus(tmpdir: Path) -> list[Path]:
    # 1. Primary BRSR Word document
    d1 = tmpdir / "brsr_primary.docx"
    doc = Document()
    doc.add_paragraph("Annual BRSR Sustainability Disclosures FY2024-25")
    for line in [
        "Total Scope 1 GHG emissions: 12,450 tCO2e (actual).",
        "Total Scope 2 GHG emissions: 8,320 tCO2e (actual).",
        "Total Scope 3 emissions: 45,200 tCO2e (estimated).",
        "Total energy consumption: 6,480 GJ during FY2024-25.",
        "Total water consumption: 38,500 kL.",
        "Total water discharged: 6,500 kL.",
        "Hazardous waste generated: 142.5 MT.",
        "Non-hazardous waste generated: 1,280 MT.",
        "Total waste generated: 1,422.5 MT.",
        "Lost time injury frequency rate (LTIFR): 0.42 per million hours.",
        "Work-related fatalities: 0 count.",
        "Women employees representation: 24.5 %.",
        "Consolidated Scope 1 emissions: 29.4 Million Tonnes CO2e.",
        "Consolidated Scope 2 emissions: 1.0 Million Tonnes CO2e.",
    ]:
        doc.add_paragraph(line)
    doc.save(d1)

    # 2. Multi-sheet Excel workbook with hidden sheet & unit conversions
    x1 = tmpdir / "facility_metrics.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Energy"
    ws.append(["Indicator", "Value", "Unit", "Period"])
    ws.append(["Total electricity consumption", 500000, "kWh", "FY2024-25"])
    ws.append(["Renewable energy consumption", 180, "MWh", "FY2024-25"])
    ws.append(["Plant B electricity consumption", 1200, "MWh", "FY2024-25"])
    hid = wb.create_sheet("Hidden_Water")
    hid.sheet_state = "hidden"
    hid.append(["Indicator", "Value", "Unit"])
    hid.append(["Total water withdrawal", 45000, "KL"])
    wb.save(x1)
    return [d1, x1]


def run_evaluation() -> dict:
    gt = json.loads((ROOT / "data" / "ground_truth.json").read_text(encoding="utf-8"))
    items = gt["items"]

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        config.DB_PATH = str(tmp / "eval.db")
        config.UPLOAD_DIR = str(tmp / "uploads")
        db.init_db()
        registry.sync_to_db()

        docs = _build_eval_corpus(tmp)
        rid = graph.start_workflow(
            "Evaluate ESG extraction, RAG, calculation, compliance, and verification",
            ["orchestrator", "document_extraction", "rag", "calculation", "compliance", "verification"],
            {
                "file_paths": [str(p) for p in docs],
                "company": "Eval Corp",
                "period": "FY2024-25",
                "activities": [
                    {"type": "intensity", "name": "energy_intensity", "numerator": 1800.0, "numerator_unit": "MWh", "denominator": 500.0, "denominator_unit": "INR Cr"},
                    {"type": "intensity", "name": "ghg_intensity", "numerator": 20770.0, "numerator_unit": "tCO2e", "denominator": 500.0, "denominator_unit": "INR Cr"},
                ],
            },
        )
        graph.execute(rid)
        wf = db.query_one("SELECT * FROM workflow_runs WHERE id=?", (rid,))
        ckpt = json.loads(wf["checkpoint"])
        extracted = db.query("SELECT * FROM metrics WHERE run_id=?", (rid,))
        calcs = db.query("SELECT * FROM calculations WHERE run_id=?", (rid,))

        ext_hits = 0
        ext_total = 0
        autofill_hits = 0
        evidence_covered = 0
        details = []

        for item in items:
            mname = item["metric"]
            exp = item["expected_value"]
            has_ev = item["has_evidence"]

            if has_ev:
                ext_total += 1
                cand = [m for m in extracted if m["name"] == mname] + [
                    {"normalized_value": c["result"], "normalized_unit": c["unit"], "ref": "calc", "quote_snippet": c["formula"]}
                    for c in calcs if c["name"] == mname
                ]
                matched = any(
                    abs(float(c["normalized_value"]) - float(exp)) <= max(1e-3, 0.02 * abs(float(exp)))
                    for c in cand
                )
                if matched:
                    ext_hits += 1
                    autofill_hits += 1

                rag_hits = hybrid_search(mname.replace("_", " "), top_k=2)
                if rag_hits or any(c.get("quote_snippet") for c in cand):
                    evidence_covered += 1
                details.append({"id": item["id"], "metric": mname, "matched": matched, "evidence_found": bool(rag_hits or cand)})
            else:
                # No-evidence items: must not hallucinate a metric
                cand = [m for m in extracted if m["name"] == mname]
                if not cand:
                    autofill_hits += 1
                    evidence_covered += 1  # correctly abstained ("No evidence found")
                details.append({"id": item["id"], "metric": mname, "matched": not cand, "abstained_correctly": not cand})

        # Validation pass rate: citation_issues == 0, sanity_issues == 0, compliance ran, workflow completed/paused cleanly
        cit_ok = len(ckpt.get("citation_issues", [])) == 0
        san_ok = len(ckpt.get("sanity_issues", [])) == 0
        comp_ok = len(ckpt.get("compliance_findings", [])) > 0
        wf_ok = wf["status"] in ("completed", "paused")
        val_checks = [cit_ok, san_ok, comp_ok, wf_ok]

        results = {
            "dataset": gt["dataset"],
            "total_items": len(items),
            "scores": {
                "extraction_accuracy": round(ext_hits / max(ext_total, 1), 4),
                "auto_fill_accuracy": round(autofill_hits / len(items), 4),
                "evidence_coverage": round(evidence_covered / len(items), 4),
                "validation_pass_rate": round(sum(val_checks) / len(val_checks), 4),
            },
            "counts": {
                "extraction_hits": ext_hits,
                "extraction_total": ext_total,
                "autofill_hits": autofill_hits,
                "evidence_covered": evidence_covered,
                "validation_checks_passed": sum(val_checks),
                "validation_checks_total": len(val_checks),
            },
            "details": details,
        }

    out_path = ROOT / "eval" / "results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results["scores"], indent=2))
    return results


if __name__ == "__main__":
    run_evaluation()
