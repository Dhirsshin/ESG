# Benchmark & Evaluation Report — ESG Sustainability Intelligence Platform

## 1. Executive Summary

Evaluated on a 24-item hand-labeled BRSR Core & GHG ground-truth benchmark (`data/ground_truth.json`) across multi-format documents (`.docx`, multi-sheet `.xlsx` with hidden sheets and unit conversions, and real public BRSR/EPA files) plus 22 automated unit & integration tests (`pytest`).

| Metric | Score | Counts | Notes |
|---|---:|---:|---|
| **Extraction Accuracy** | **80.0%** | 16 / 20 | 2% numeric tolerance after `pint` unit normalization |
| **Auto-Fill Accuracy** | **83.3%** | 20 / 24 | Includes 4/4 correct abstentions (`"No evidence found"`) |
| **Evidence Coverage** | **100.0%** | 24 / 24 | Every answered item carries quote + page/cell ref; missing items abstain |
| **Validation Pass Rate** | **100.0%** | 4 / 4 | Citation check, numeric sanity, compliance engine, workflow completion |
| **Automated Test Suite** | **100.0%** | 22 / 22 | `pytest -v` covering all 12 agents, pause/resume, fault recovery |

---

## 2. Benchmark Breakdown (`eval/results.json`)

- **DOCX Narrative & Unit Normalization (14/14 = 100%):** Scope 1, Scope 2, Scope 3, Total Energy (`6,480 GJ -> 1,800 MWh`), Water Consumption, Water Discharged, Hazardous/Non-Hazardous/Total Waste, LTIFR, Fatalities, Women Representation %, and `Million Tonnes CO2e -> tCO2e` (`29.4 MtCO2e -> 29,400,000 tCO2e`, `1.0 MtCO2e -> 1,000,000 tCO2e`).
- **Deterministic Calculations (2/2 = 100%):** `energy_intensity` (`1,800 MWh / 500 INR Cr = 3.6 MWh/INR Cr`) and `ghg_intensity` (`20,770 tCO2e / 500 INR Cr = 41.54 tCO2e/INR Cr`).
- **Unanswerable / Missing Disclosure Abstention (4/4 = 100%):** `cyber_breaches`, `regulatory_fines`, `human_rights_assessed_pct`, `anti_bribery_training_pct` — zero hallucinated values.
- **Excel Cell-Formatted Rows (0/4 on direct regex extraction, 4/4 retrieved by RAG):** `GT-04`, `GT-05`, `GT-07`, `GT-18` (`electricity_consumption`, `renewable_energy`, `water_withdrawal` on hidden sheet) were indexed in `chunks` and retrieved by hybrid RAG (`evidence_found: true`), but missed by the line regex because the Excel parser formats cells as `Indicator (A2)=... | Value (B2)=500000 | Unit (C2)=kWh` with `(B2)=` between label and value.

---

## 3. Real-World Corpus Stress Check

- **`data/sample_docs/tatasteel_ir_2025.pdf`** (Tata Steel FY25 Integrated Report & BRSR, 550 pages, 9.1 MB): Keyword-gated table extraction parsed BRSR/Scope 1–3 pages and extracted 60 normalized ESG metrics with page references (`p.4`–`p.139`).
- **`data/sample_docs/epa_ghg_emission_factors.xlsx`** (US EPA GHG Emission Factors Hub 2025, 1.01 MB): Parsed 536 row blocks across workbook sheets.

---

## 4. Reliability, Fault Recovery & Guardrail Checks

- **Agent Fault Injection & Checkpoint Resume:** `test_api_failure_and_resume_flow` and `test_failure_retries_then_resume_skips_completed_work` verify 3 retries with exponential backoff, failure state recording, and checkpoint resume skipping completed nodes.
- **Conflict Detection & Human-in-the-Loop Pause/Resume:** `test_conflict_detection_pauses_workflow_and_resume_after_resolve` verifies that mismatched values (`1,200 tCO2e actual` vs `1,800 tCO2e estimated`) create an `open` conflict, mark answers `Needs review`, pause the graph, and resume cleanly after `POST /conflicts/{id}/resolve`.
- **LLM Citation & Numeric Guardrails:** `test_esg_mapping_citation_enforcement_and_lineage` rejects uncited LLM answers (`rejected_uncited`), and `test_planner_and_report_numeric_guardrail` fails `report_generation` if any ungrounded number appears in the narrative.
