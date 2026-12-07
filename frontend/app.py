"""ESG Sustainability Intelligence Platform — Streamlit Dashboard."""
import os
import time
import httpx
import streamlit as st

API = os.getenv("BACKEND_URL", "http://localhost:8000")

st.set_page_config(page_title="ESG Sustainability Intelligence Platform", layout="wide")
st.title("ESG Sustainability Intelligence Platform")


def api_get(path: str, params: dict | None = None):
    try:
        r = httpx.get(f"{API}{path}", params=params, timeout=15)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        st.error(f"API GET {path} failed: {e}")
        return None


def api_post(path: str, json_body: dict | None = None):
    try:
        r = httpx.post(f"{API}{path}", json=json_body, timeout=30)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        st.error(f"API POST {path} failed: {e}")
        return None


page = st.sidebar.radio(
    "Navigation",
    [
        "Run Workflow",
        "Live Workflow",
        "Questionnaire",
        "Lineage Drawer",
        "Conflicts & Approvals",
        "Monitoring",
        "Evaluation Scores",
        "Failure Recovery",
    ],
)

runs = api_get("/workflows") or []
run_ids = [r["id"] for r in runs]
selected_run = st.sidebar.selectbox("Active Workflow Run", run_ids) if run_ids else None

# 1. Run Workflow
if page == "Run Workflow":
    st.header("Upload Documents & Start Workflow")
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("1. Upload ESG Document (PDF / Excel / Word)")
        up_file = st.file_uploader("Choose file", type=["pdf", "xlsx", "xlsm", "docx", "csv", "txt"])
        up_company = st.text_input("Company", value="Tata Steel")
        up_period = st.text_input("Reporting Period", value="FY2024-25")
        up_source = st.selectbox("Source Type", ["primary", "secondary"])
        if st.button("Upload Document") and up_file is not None:
            r = httpx.post(
                f"{API}/documents/upload",
                files={"file": (up_file.name, up_file.getvalue())},
                data={"company": up_company, "period": up_period, "source_type": up_source},
                timeout=30,
            )
            if r.status_code == 200:
                st.success(f"Uploaded: {r.json()['filename']} (id={r.json()['id']})")
            else:
                st.error(r.text)

        docs = api_get("/documents") or []
        if docs:
            st.dataframe(docs, use_container_width=True)

    with col2:
        st.subheader("2. Configure & Launch Multi-Agent Workflow")
        objective = st.text_area(
            "ESG Objective",
            value="Extract ESG metrics, map BRSR Core questionnaire with evidence, compute Scope 1/2/3 & intensity, verify conflicts and compliance.",
        )
        agents = api_get("/agents") or []
        agent_names = [a["name"] for a in agents]
        pipeline = st.multiselect("Pipeline Agents (leave empty for canonical order)", agent_names, default=[])
        if st.button("Start Workflow", type="primary"):
            payload = {
                "objective": objective,
                "pipeline": pipeline or None,
                "params": {"company": up_company, "period": up_period, "framework": "BRSR"},
            }
            res = api_post("/workflows", payload)
            if res:
                st.success(f"Started workflow run_id = {res['run_id']}")

# 2. Live Workflow
elif page == "Live Workflow":
    st.header("Live Workflow Status & Execution Timeline")
    if not selected_run:
        st.info("No workflow runs yet.")
    else:
        auto = st.checkbox("Auto-refresh every 2s", value=False)
        wf = api_get(f"/workflows/{selected_run}")
        if wf:
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Status", wf["status"])
            c2.metric("Completed Nodes", len(wf.get("completed", [])))
            c3.metric("Failed Node", wf.get("failed_node") or "None")
            c4.metric("Started", wf.get("started_at") or "")
            if wf.get("error"):
                st.error(wf["error"])

        st.subheader("Agent Traces")
        traces = api_get("/traces", {"run_id": selected_run}) or []
        if traces:
            st.dataframe(traces, use_container_width=True)

        st.subheader("Audit Timeline")
        audit = api_get("/audit", {"run_id": selected_run}) or []
        if audit:
            st.dataframe(audit, use_container_width=True)

        if auto and wf and wf["status"] in ("pending", "running"):
            time.sleep(2)
            st.rerun()

# 3. Questionnaire
elif page == "Questionnaire":
    st.header("Auto-Filled Questionnaire & Evidence")
    qs = api_get("/questionnaires") or []
    if not qs:
        st.info("No questionnaires loaded yet. Run esg_mapping in a workflow.")
    else:
        qmap = {f"{q['id']}: {q['name']} ({q['framework']})": q["id"] for q in qs}
        sel_q = st.selectbox("Questionnaire", list(qmap.keys()))
        qid = qmap[sel_q]
        ans = api_get(f"/questionnaires/{qid}/answers", {"run_id": selected_run} if selected_run else None) or []
        if ans:
            rows = [
                {
                    "id": a["id"],
                    "q_ref": a["q_ref"],
                    "section": a["section"],
                    "question": a["question_text"],
                    "value": a["value"],
                    "unit": a["unit"],
                    "status": a["status"],
                    "confidence": a["confidence"],
                    "sources": "; ".join(f"{e.get('filename','')} ({e.get('page_or_cell','')})" for e in a.get("evidence", [])),
                }
                for a in ans
            ]
            st.dataframe(rows, use_container_width=True)

        st.subheader("Deterministic Calculations")
        calcs = api_get("/calculations", {"run_id": selected_run} if selected_run else None) or []
        if calcs:
            st.dataframe(calcs, use_container_width=True)

        st.subheader("Compliance Findings")
        comp = api_get("/compliance", {"run_id": selected_run} if selected_run else None) or []
        if comp:
            st.dataframe(comp, use_container_width=True)

# 4. Lineage Drawer
elif page == "Lineage Drawer":
    st.header("Full Audit Lineage")
    aid = st.number_input("Answer ID", min_value=1, step=1, value=1)
    if st.button("Inspect Lineage"):
        lin = api_get(f"/answers/{int(aid)}/lineage")
        if lin:
            st.subheader("1. Question & Final Answer")
            st.json(lin["answer"])
            st.subheader("2. Agent Task")
            st.json(lin["agent_run"])
            st.subheader("3. Supporting Evidence")
            st.json(lin["evidence"])
            st.subheader("4. Calculations")
            st.json(lin["calculations"])
            st.subheader("5. Conflicts & Approvals")
            st.json({"conflicts": lin["conflicts"], "approvals": lin["approvals"]})

# 5. Conflicts & Approvals
elif page == "Conflicts & Approvals":
    st.header("Data Conflicts & Human-in-the-Loop Approvals")
    conflicts = api_get("/conflicts", {"run_id": selected_run} if selected_run else None) or []
    if not conflicts:
        st.success("No conflicts detected.")
    else:
        for c in conflicts:
            with st.expander(f"Conflict #{c['id']} — {c['metric_key']} [{c['status']}] ({c['conflict_type']})", expanded=(c["status"] == "open")):
                st.json(c["candidates"])
                if c["status"] == "open":
                    val = st.text_input("Resolved Value", key=f"val_{c['id']}")
                    note = st.text_input("Approval Note", key=f"note_{c['id']}")
                    if st.button("Approve & Resolve", key=f"btn_{c['id']}"):
                        res = api_post(f"/conflicts/{c['id']}/resolve", {"resolved_value": val, "resolved_by": "esg_reviewer", "note": note})
                        if res:
                            st.success("Conflict resolved!")
                            st.rerun()
        if selected_run and st.button("Resume Paused Workflow"):
            res = api_post(f"/workflows/{selected_run}/resume")
            if res:
                st.success("Workflow resumed!")

# 6. Monitoring
elif page == "Monitoring":
    st.header("Agent Observability: Tokens, Latency, Cost & Errors")
    summary = api_get("/metrics/summary")
    if summary:
        totals = summary.get("totals") or {}
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Total LLM Calls", totals.get("llm_calls", 0))
        c2.metric("Tokens In", totals.get("tokens_in", 0))
        c3.metric("Tokens Out", totals.get("tokens_out", 0))
        c4.metric("Total Cost (USD)", f"${totals.get('cost', 0):.4f}")
        st.subheader("Per-Agent Breakdown")
        st.dataframe(summary.get("per_agent") or [], use_container_width=True)

    st.subheader("Dynamic Agent Registry")
    agents = api_get("/agents") or []
    st.dataframe(agents, use_container_width=True)

# 7. Evaluation Scores
elif page == "Evaluation Scores":
    st.header("Ground-Truth Evaluation Scores")
    ev = api_get("/evaluation")
    if not ev or ev.get("status") == "not_run":
        st.info("Evaluation has not been run yet. Run `python eval/run_eval.py`.")
    else:
        scores = ev.get("scores", {})
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Extraction Accuracy", f"{scores.get('extraction_accuracy', 0)*100:.1f}%")
        c2.metric("Auto-Fill Accuracy", f"{scores.get('auto_fill_accuracy', 0)*100:.1f}%")
        c3.metric("Evidence Coverage", f"{scores.get('evidence_coverage', 0)*100:.1f}%")
        c4.metric("Validation Pass Rate", f"{scores.get('validation_pass_rate', 0)*100:.1f}%")
        st.json(ev)

# 8. Failure Recovery
elif page == "Failure Recovery":
    st.header("Fault Injection & Recovery Demo")
    faults = api_get("/faults") or {"active": []}
    st.write("Active Injected Faults:", faults["active"])

    agents = api_get("/agents") or []
    target = st.selectbox("Select Agent to Fault", [a["name"] for a in agents]) if agents else None
    col1, col2 = st.columns(2)
    with col1:
        if target and st.button("Inject Fault"):
            api_post("/faults", {"agent": target})
            st.warning(f"Injected fault into '{target}'")
            st.rerun()
    with col2:
        if st.button("Clear All Faults"):
            api_post("/faults", {"agent": None})
            st.success("Cleared all faults")
            st.rerun()

    if selected_run:
        st.subheader(f"Resume Workflow: {selected_run}")
        if st.button("Clear Faults & Resume Workflow", type="primary"):
            res = api_post(f"/workflows/{selected_run}/resume")
            if res:
                st.success(f"Resumed {selected_run}!")
