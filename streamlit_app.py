import streamlit as st

from app.models.investigation import InvestigationRequest
from app.services.deterministic_run import (
    commits_from_local,
    commits_from_remote,
    run_deterministic,
)
from app.services.investigation import InvestigationError, InvestigationService
from app.services.report import render_incident_report

st.set_page_config(
    page_title="SRE Incident Assistant",
    page_icon="🚨",
    layout="wide",
)

st.title("🚨 SRE Incident Assistant")
st.caption("Evidence-backed incident investigation and root cause analysis.")

DETERMINISTIC = "Deterministic, no model"
LLM = "LLM investigation"

with st.form("incident_form"):
    mode = st.radio(
        "Investigation mode",
        [DETERMINISTIC, LLM],
        horizontal=True,
        help=(
            "The deterministic run correlates the log with recent changes and needs no "
            "API key. The LLM investigation reads the same evidence and asks a model to "
            "reason over it."
        ),
    )
    title = st.text_input("Incident title", placeholder="API latency regression")
    description = st.text_area(
        "Incident description",
        placeholder="Latency increased after the latest deployment.",
    )
    severity = st.selectbox("Severity", ["low", "medium", "high", "critical"], index=1)
    error_message = st.text_input("Error message (optional)")
    repository = st.text_input(
        "GitHub repository",
        placeholder="owner/repository or https://github.com/owner/repository",
    )
    git_path = st.text_input(
        "Local git checkout (deterministic mode, optional)",
        placeholder="/srv/app",
        help=(
            "Read the change history from a checkout on this machine instead of GitHub. "
            "Leave it empty to use the repository above, which needs GITHUB_TOKEN."
        ),
    )
    uploaded = st.file_uploader(
        "Incident log (.log, .txt, .json)",
        type=["log", "txt", "json"],
    )
    submitted = st.form_submit_button("Investigate", type="primary")

if submitted:
    if not title or not description:
        st.error("Incident title and description are required.")
        st.stop()

    log_content = ""
    log_filename = "incident.log"
    if uploaded is not None:
        log_content = uploaded.getvalue().decode("utf-8", errors="replace")
        log_filename = uploaded.name

    request = InvestigationRequest(
        incident={
            "title": title,
            "description": description,
            "severity": severity,
            "error_message": error_message or None,
            "github_repository": repository or None,
        },
        log_content=log_content,
        log_filename=log_filename,
        github_repository=repository or None,
    )

    if mode == DETERMINISTIC:
        if not log_content:
            st.error("The deterministic run needs a log file to correlate against.")
            st.stop()
        if not git_path and not repository:
            st.error(
                "Point the run at a local checkout or a GitHub repository, "
                "otherwise there is no change history to correlate with."
            )
            st.stop()

        with st.spinner("Correlating the log with recent changes..."):
            try:
                commits = (
                    commits_from_local(git_path.strip(), limit=10)
                    if git_path
                    else commits_from_remote(repository, limit=10)
                )
                run = run_deterministic(request, commits)
            except Exception as exc:  # noqa: BLE001 - the reason belongs on screen
                st.error(f"Deterministic run failed: {exc}")
                st.stop()

        st.success("Correlation complete. No model was called.")

        card = run.card
        st.subheader("Incident Card")
        st.code(card, language="text")
        st.download_button(
            "Download incident card",
            data=card,
            file_name="incident-card.txt",
            mime="text/plain",
        )

        summary_col, confidence_col = st.columns(2)
        with summary_col:
            st.subheader("Verdict")
            st.write(run.result.root_cause)
        with confidence_col:
            st.subheader("Confidence")
            st.metric("Confidence", f"{run.result.confidence:.0%}")

        st.subheader("Findings")
        for finding_id, text in run.findings():
            st.markdown(f"**{finding_id}** — {text}")

        st.subheader("Evidence")
        for item in run.result.evidence:
            with st.expander(f"{item.id} · {item.source_type} · relevance {item.relevance:.0%}"):
                st.caption(item.source_ref)
                st.code(item.content[:8000])

        st.warning("Advisory only. Confirm the finding before changing production.")
        st.stop()

    with st.spinner("Collecting evidence and investigating..."):
        try:
            result = InvestigationService().investigate(request)
        except InvestigationError as exc:
            st.error(str(exc))
            st.stop()

    st.success("Investigation completed.")

    summary_col, confidence_col = st.columns(2)
    with summary_col:
        st.subheader("Root Cause")
        st.write(result.root_cause)
    with confidence_col:
        st.subheader("Confidence")
        st.metric("Confidence", f"{result.confidence:.0%}")

    st.subheader("Evidence")
    for item in result.evidence:
        with st.expander(f"{item.id} · {item.source_type} · relevance {item.relevance:.0%}"):
            st.caption(item.source_ref)
            st.code(item.content[:8000])

    st.subheader("Hypotheses")
    for hypothesis in result.hypotheses:
        st.markdown(f"**{hypothesis.title}** — {hypothesis.confidence:.0%}")
        st.write(hypothesis.explanation)
        st.caption(
            "Supporting: "
            + (", ".join(hypothesis.supporting_evidence_ids) or "None")
        )

    st.subheader("Recommended Remediation")
    st.write(result.remediation.summary)
    st.write(result.remediation.rationale)
    st.warning("Human review is required before any production change.")

    st.subheader("Incident Report")
    report = render_incident_report(result)
    st.download_button(
        "Download Markdown report",
        data=report,
        file_name="incident-report.md",
        mime="text/markdown",
    )
    st.code(report, language="markdown")
