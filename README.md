# ESG Sustainability Intelligence Platform

Autonomous 12-agent AI platform for ESG Sustainability Reporting & Intelligence (BRSR, GRI, GHG Protocol) with deterministic emissions calculations, strict evidence citations, conflict detection with human-in-the-loop pause/resume, full audit lineage, and fault recovery.

## Tech Stack
- **Orchestration & Agents:** Python 3.12+, LangGraph, Pydantic v2, FastAPI, Uvicorn
- **LLM Gateway:** Anthropic (`LLMGateway` with token, latency, cost, retry, and JSON schema validation)
- **Document Extraction:** `pdfplumber`, `openpyxl` (hidden sheets, merged cells, formula text & cached values), `python-docx`, `pint` unit normalization
- **Hybrid RAG:** `rank-bm25` + `scikit-learn` TF-IDF cosine similarity fused via Reciprocal Rank Fusion (RRF), metadata filtering (`period`, `company`, `facility`), primary/secondary tagging, and Jaccard near-duplicate grouping
- **Deterministic Calculation & Compliance:** Plain-Python Scope 1, Scope 2 (location & market-based), Scope 3, and intensity KPIs backed by versioned CEA India, UK DEFRA 2024, and US EPA 2024 emission factors; YAML-driven compliance engine (`applicability -> materiality -> evidence`)
- **Database & Observability:** SQLite (WAL mode) with `workflow_runs`, `agent_runs`, `llm_calls`, `tool_calls`, `audit_log`, `conflicts`, `approvals`, and full answer lineage
- **Dashboard & Deployment:** Streamlit (`frontend/app.py`), Docker & `docker-compose.yml`

## Architecture
See [docs/architecture.md](docs/architecture.md) for the multi-agent workflow diagram and SQLite ER schema.

The 12 registered agents in `backend/app/agents/`:
1. `orchestrator` — dispatches workflow, normalizes params, writes audit entries
2. `planner` — LLM structured JSON task plan
3. `research` — LLM + rule-based external research query planner
4. `web_search` — candidate sustainability URL discovery
5. `web_scraping` — `robots.txt`-aware, rate-limited `httpx` + `BeautifulSoup` scraper
6. `document_extraction` — PDF/Excel/Word universal parser, chunker, and `pint` metric normalizer
7. `rag` — hybrid BM25 + TF-IDF + RRF retrieval with near-duplicate grouping
8. `esg_mapping` — column-agnostic questionnaire parser + LLM mapping + strict citation enforcement
9. `calculation` — deterministic Scope 1, 2 (location/market), 3, and intensity KPIs
10. `compliance` — YAML framework evaluation (`Compliant`, `Non-compliant`, `Disclosure missing`, `Not applicable`)
11. `verification` — conflict detection, citation existence check, sanity checks, pause-for-approval
12. `report_generation` — filled Excel questionnaire + Jinja2 summary report with numeric guardrail

## Local Setup

```bash
cd esg-platform
cp .env.example .env
# Edit .env and set ANTHROPIC_API_KEY=...

# 1. Backend
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# 2. Frontend (in a new terminal)
cd ../frontend
pip install -r requirements.txt
streamlit run app.py --server.port 8501
```

## Docker Deployment
```bash
docker compose up --build
```
- Backend API: `http://localhost:8000/docs`
- Streamlit Dashboard: `http://localhost:8501`

## Environment Variables
| Variable | Description | Default |
|---|---|---|
| `ANTHROPIC_API_KEY` | Anthropic API key for `LLMGateway` | *(required for LLM agents)* |
| `LLM_MODEL` | Model identifier | `claude-sonnet-5-5` |
| `LLM_PRICE_IN_PER_MTOK` | Input token price (USD/MTok) | `0` |
| `LLM_PRICE_OUT_PER_MTOK` | Output token price (USD/MTok) | `0` |
| `DATABASE_PATH` | SQLite database path | `./data/esg.db` |
| `UPLOAD_DIR` | Uploaded document directory | `./data/uploads` |
| `AGENT_MAX_RETRIES` | Max retries per agent on transient error | `3` |
| `FAIL_AGENT` | Optional fault injection agent name | `""` |

## Datasets, Tests & Evaluation Scores

- **Real Public Documents:** `data/sample_docs/tatasteel_ir_2025.pdf` (Tata Steel FY25 Integrated Report & BRSR, 550 pages) and `data/sample_docs/epa_ghg_emission_factors.xlsx` (US EPA GHG Emission Factors Hub 2025).
- **Questionnaire:** `data/questionnaires/brsr_core_36.json` (36 BRSR Core & Essential indicators).
- **Ground-Truth Benchmark:** `data/ground_truth.json` (24 hand-labeled items including unit conversions, consolidated/facility metrics, and 4 unanswerable items).

Run tests and evaluation:
```bash
cd backend
pytest -v
cd ..
python eval/run_eval.py
```

Latest evaluation results (`eval/results.json`):
- **Extraction Accuracy:** `80.0%` (`16/20`)
- **Auto-Fill Accuracy:** `83.3%` (`20/24`)
- **Evidence Coverage:** `100.0%` (`24/24`)
- **Validation Pass Rate:** `100.0%` (`4/4`)
- **Unit & Integration Tests:** `22/22` passing

## Demo Video Script
1. **Document Upload & Workflow Start:** Open **Run Workflow**, upload `tatasteel_ir_2025.pdf` / `epa_ghg_emission_factors.xlsx`, and start a workflow.
2. **Live Monitoring:** Switch to **Live Workflow** and **Monitoring** to show real-time agent traces, tokens, latency, and audit log.
3. **Questionnaire & Lineage:** Open **Questionnaire** to view auto-filled BRSR answers with confidence and source refs, then inspect an Answer ID in **Lineage Drawer** (`question -> agent_run -> evidence -> calculation -> answer`).
4. **Conflict Detection & Approval:** Open **Conflicts & Approvals**, inspect a flagged mismatch (`value_mismatch` / `actual_vs_estimated`), approve a resolution, and click **Resume Paused Workflow**.
5. **Failure Recovery:** Open **Failure Recovery**, inject a fault into `calculation`, run a workflow (watch 3 retries and failure), clear the fault, and click **Resume Workflow** (completed nodes are skipped via checkpoint).
