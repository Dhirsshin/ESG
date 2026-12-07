# ESG Sustainability Intelligence Platform — Architecture & Database Schema

## 1. Multi-Agent System Architecture

```mermaid
flowchart LR
    UI["Streamlit Dashboard (8501)"] --> API["FastAPI Backend (8000)"]
    API --> LG["LangGraph State Machine + Checkpointer"]
    LG --> A1["1. orchestrator"]
    A1 --> A2["2. planner (LLM)"]
    A2 --> A3["3. research (LLM+Code)"]
    A3 --> A4["4. web_search"]
    A4 --> A5["5. web_scraping (robots.txt)"]
    A5 --> A6["6. document_extraction (PDF/XLSX/DOCX + Pint)"]
    A6 --> A7["7. rag (BM25 + TF-IDF + RRF + Dedupe)"]
    A7 --> A8["8. esg_mapping (LLM + Citation Rule)"]
    A8 --> A9["9. calculation (Python + CEA/DEFRA/EPA)"]
    A9 --> A10["10. compliance (YAML: App->Mat->Ev)"]
    A10 --> A11["11. verification (Conflicts + Pause/Resume)"]
    A11 -->|No open conflicts| A12["12. report_generation (Jinja2 + Numeric Guardrail)"]
    A11 -->|Open conflicts| HITL["Human Approval (/conflicts/{id}/resolve)"]
    HITL -->|/workflows/{id}/resume| A12
```

## 2. SQLite Audit & Domain Schema

```mermaid
erDiagram
    workflow_runs ||--o{ agent_runs : has
    agent_runs ||--o{ llm_calls : logs
    agent_runs ||--o{ tool_calls : logs
    workflow_runs ||--o{ audit_log : records
    documents ||--o{ chunks : contains
    documents ||--o{ metrics : yields
    questionnaires ||--o{ questions : has
    questions ||--o{ answers : answered_by
    answers ||--o{ evidence : cited_by
    emission_factors ||--o{ calculations : used_in
    workflow_runs ||--o{ conflicts : detects
    conflicts ||--o{ approvals : resolved_by
    workflow_runs ||--o{ compliance_findings : produces
```
