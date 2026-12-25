import asyncio
import base64
from pathlib import Path
import os
import streamlit as st
from agents import Runner, set_tracing_disabled, OpenAIResponsesModel
from openai import AsyncOpenAI
from agent import agent
from kube_tools import Investigation, list_pods, manual_commands, NAMESPACE

st.set_page_config(page_title="CoachDevOps Kubernetes AI Agent",
                   page_icon="☸️", layout="wide")
set_tracing_disabled(True)
logo_path = Path(__file__).resolve().parent / "assets" / "coachdevops-logo.webp"
logo_html = ""
if logo_path.is_file():
    logo_b64 = base64.b64encode(logo_path.read_bytes()).decode("ascii")
    logo_html = f'<img class="lab-logo" alt="CoachDevOps" src="data:image/webp;base64,{logo_b64}">'
st.markdown(
    '''
<style>
.block-container {max-width:1280px;padding-top:2.5rem;padding-bottom:2rem}
.lab-hero {background:linear-gradient(115deg,#102b50,#164c8d);
color:white;padding:20px 24px;border-radius:14px;margin-bottom:12px;
display:flex;align-items:center;gap:24px;flex-wrap:wrap}
.lab-logo {display:block;width:260px;max-width:100%;height:auto;
background:#fff;padding:8px 12px;border-radius:8px;box-sizing:border-box}
.lab-hero h2 {color:white;margin:0;padding:0;font-size:30px}
.lab-hero p {color:#dbeafe;margin:6px 0 0}
div[data-testid="stFormSubmitButton"] button[kind="primary"],
button[data-testid="stBaseButton-primaryFormSubmit"] {
background-color:#175bd4 !important;color:#fff !important;border-color:#175bd4 !important;
}
div[data-testid="stFormSubmitButton"] button[kind="primary"]:hover,
button[data-testid="stBaseButton-primaryFormSubmit"]:hover {background-color:#124aaf !important}
@media(max-width:600px){.lab-hero{gap:12px;padding:16px}.lab-logo{width:220px}.lab-hero h2{font-size:24px}}
</style>
<div class="lab-hero">'''
    + logo_html
    + '<div><h2>Kubernetes AI Agent</h2>'
      '<p>AI Lab 03 · Pod health and troubleshooting · Read-only</p></div></div>',
    unsafe_allow_html=True,
)

async def analyze(pod, question, investigation):
    # Use a fresh async client for each investigation, including repeat runs.
    async with AsyncOpenAI() as client:
        run_agent = agent.clone(model=OpenAIResponsesModel(
            model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"), openai_client=client))
        return await Runner.run(run_agent, question, context=investigation, max_turns=10)

def clear_report():
    for key in ("investigation", "report", "analysis_error"):
        st.session_state.pop(key, None)

context = os.getenv("KUBE_CONTEXT", "").strip()
left, right = st.columns([4, 1])
left.caption(f"Context: {context or 'Not configured'}  ·  Namespace: {NAMESPACE}")
refresh = right.button("↻ Refresh pods", use_container_width=True)
if refresh or "pods" not in st.session_state:
    clear_report()
    try:
        st.session_state.pods = list_pods()
        st.session_state.pop("pod_error", None)
    except (RuntimeError, ValueError, KeyError, TypeError) as error:
        st.session_state.pods = []
        st.session_state.pod_error = (str(error) if isinstance(error, RuntimeError)
                                       else "Invalid Kubernetes response.")

if "pod_error" in st.session_state:
    st.error(st.session_state.pod_error)
    st.stop()
rows = st.session_state.pods
ready = sum(row["ready"] for row in rows)
a,b,c,d = st.columns(4)
a.metric("Cluster", "Connected", border=True)
b.metric("Lab pods", len(rows), border=True)
c.metric("Ready", ready, border=True)
d.metric("Not ready", len(rows)-ready, border=True)
st.subheader("Lab pod inventory")
if not rows:
    st.info("No lab pods found. Deploy the lab workload and refresh.")
    st.stop()
st.dataframe([
    {"Health": "🟢 Ready" if r["ready"] else "🔴 Not ready",
     "Pod": r["pod"], "Phase": r["phase"], "Container state": r["reason"],
     "Restarts": r["restarts"]} for r in rows
], hide_index=True, use_container_width=True)
st.caption("Inventory is a snapshot. Refresh after a rollout; a Running phase alone does not establish container readiness.")

by_name = {r["pod"]: r for r in rows}
names = list(by_name)
if st.session_state.get("selected_pod") not in names:
    st.session_state.pop("selected_pod", None)
pod = st.selectbox("Select a pod to investigate", names,
    format_func=lambda n: ("🟢 Ready · " if by_name[n]["ready"] else "🔴 Not ready · ") + n,
    key="selected_pod", on_change=clear_report)
if st.session_state.get("investigation") and st.session_state.investigation.pod != pod:
    clear_report()
with st.form("investigate"):
    question = st.text_area("Ask your agent", "What is the health of this pod, and what evidence supports it?", height=80)
    submit = st.form_submit_button("Investigate pod", type="primary", use_container_width=True)
if submit:
    clear_report()
    if not os.getenv("OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY") == "your-openai-api-key":
        st.error("Configure OPENAI_API_KEY in your private .env.")
    elif not question.strip():
        st.warning("Enter a question.")
    else:
        i = Investigation(pod=pod)
        with st.spinner("Investigating pod status, Kubernetes events and container logs..."):
            try:
                result = asyncio.run(analyze(pod, question, i))
                st.session_state.report = result.final_output
            except Exception as error:
                st.session_state.analysis_error = f"Analysis failed ({type(error).__name__}). Check API configuration and access."
        st.session_state.investigation = i

if "investigation" in st.session_state:
    i = st.session_state.investigation
    status = i.status
    st.divider()
    st.subheader("Investigation results")
    st.caption(i.pod)
    a,b,c = st.columns(3)
    a.metric("Pod phase", status.get("phase", "Unknown"), border=True)
    b.metric("Container ready", "Yes" if status.get("ready") else "No" if status else "Unknown", border=True)
    c.metric("Restart count", status.get("restarts", "—"), border=True)
    if status:
        if status.get("phase") == "Running" and status.get("ready"):
            st.success("Container is ready at investigation time.")
        else:
            st.warning("Container is not ready: " + str(status.get("reason", "Unknown")))
    tools = [("get_pod_status", "Pod status"), ("get_pod_events", "Kubernetes events"),
             ("get_container_logs", "Container logs")]
    complete = all(name in i.activity for name, _ in tools)
    st.subheader("Evidence collected")
    for col, (name, title) in zip(st.columns(3), tools):
        if name in i.activity:
            col.success("✓ " + title)
        else:
            col.warning("Not retrieved: " + title)
    if not complete:
        st.warning("Incomplete evidence. Treat the AI report as provisional and retry before applying a fix.")
    if st.session_state.get("analysis_error"):
        st.error(st.session_state.analysis_error)
    if i.errors:
        with st.expander("Evidence collection issues", expanded=True):
            for error in dict.fromkeys(i.errors):
                st.warning(error)
    if "report" in st.session_state:
        with st.container(border=True):
            st.subheader("AI troubleshooting report")
            st.markdown(st.session_state.report)
    fix, validation = manual_commands(i)
    with st.container(border=True):
        st.subheader("Recommended fix — manual commands")
        if fix:
            st.warning("Review the evidence and target before running this in your terminal. The agent never applies changes.")
            st.code("\n".join(fix), language="bash")
            st.caption("This rollout replaces the failing pod. The healthy comparison deployment is unchanged.")
        elif status.get("phase") == "Running" and status.get("ready"):
            st.success("No remediation needed.")
        else:
            st.info("No verified repair command is available. Inspect the evidence and verify the workload owner first.")
        if validation:
            st.subheader("Validation — manual commands")
            st.code("\n".join(validation), language="bash")
            if fix:
                st.caption("Expected: rollout succeeds, replacement pod is Running and Ready, and logs show Application started successfully. Refresh pods, select the new pod and investigate again.")
            else:
                st.caption("Check readiness, restart count and recent logs; refresh the inventory before investigating again.")
    with st.expander("Inspect actual Kubernetes evidence"):
        status_tab, events_tab, logs_tab = st.tabs(["Status", "Events", "Logs"])
        with status_tab:
            st.json(status)
        with events_tab:
            if "get_pod_events" not in i.activity:
                st.warning("Events not retrieved.")
            elif not i.events:
                st.info("No recent events returned for this pod.")
            else:
                st.dataframe(i.events, hide_index=True, use_container_width=True)
        with logs_tab:
            if i.logs:
                st.code(i.logs, language="text")
            else:
                st.info("No logs retrieved.")
    st.caption("Read-only agent. Review any suggested command before applying it manually.")
