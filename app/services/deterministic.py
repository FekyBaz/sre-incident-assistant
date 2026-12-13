"""A complete investigation with no model in the loop.

Everything here is derived from the log and the change history.  The model is an
optional narrator on top (see :mod:`app.services.narrator`); it is never the
thing that decides what happened.  That is what lets the tool work at 03:00 with
no API key, no quota and no network.
"""

from __future__ import annotations

from app.models.incident import (
    Evidence,
    Hypothesis,
    InvestigationResult,
    Remediation,
    SuspectChange,
    TimelineEvent,
)
from app.models.investigation import InvestigationRequest
from app.services.correlation import Correlation, correlate
from app.tools.changes import ChangeCommit

REMEDIATION_BY_SIGNAL: dict[str, tuple[str, str]] = {
    "db_call_in_loop": (
        (
            "Move the per-item query out of the loop: fetch every child row for the whole "
            "batch in one query and map the results back by parent id, then confirm the query "
            "count per request returns to a constant before rolling forward."
        ),
        (
            "The diff adds one database round trip per iteration, which turns a single request "
            "into as many queries as there are rows."
        ),
    ),
    "timeout_weakened": (
        "Restore a bounded timeout (or lower it) on the affected call before anything else, "
        "so a slow dependency fails fast instead of holding request threads.",
        "A call that used to give up is now allowed to hang, which is how one slow dependency "
        "becomes a saturated service.",
    ),
    "unbounded_retry": (
        "Bound the retry loop with an attempt cap and a backoff sleep, and make the failure "
        "visible instead of silent.",
        "An unbounded retry with no sleep turns an upstream failure into a local outage.",
    ),
    "resource_limit_change": (
        "Compare the new pool/worker limit against the database or upstream capacity and "
        "restore the previous value unless the capacity was raised with it.",
        "A pool or worker limit change is the most common way to exhaust a downstream "
        "connection budget.",
    ),
    "config_file_changed": (
        "Diff the changed configuration against the last known-good revision and roll back "
        "the single value that differs.",
        "Configuration changes take effect without a code deploy and are frequently the "
        "only thing that differs between working and failing.",
    ),
    "unbounded_growth": (
        "Give the collection a bound: an LRU or size limit, or an eviction on insert, and "
        "confirm the process memory flattens under the same load before rolling forward.",
        "A cache that only ever grows turns steady traffic into steadily rising memory, and "
        "the restart is what finally makes it visible.",
    ),
    "debug_flag_added": (
        "Check whether the new debug or feature flag enables an expensive code path, and "
        "turn it off to confirm.",
        "A flag flip is a cheap, reversible experiment that isolates the new behaviour.",
    ),
}

GENERIC_REMEDIATION = (
    "Roll back {sha} on one instance and watch the failing signal: if it disappears, the "
    "change is the cause and the rollback is the fix; if it does not, keep the change and "
    "look upstream.",
    "A single-instance rollback is the fastest reversible test of the correlation, and it "
    "costs one instance of capacity.",
)


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _evidence_from_log(correlation: Correlation) -> list[Evidence]:
    evidence: list[Evidence] = []
    for index, signature in enumerate(correlation.report.top(6), start=1):
        first = signature.first_seen.strftime("%H:%M:%SZ") if signature.first_seen else "no timestamp"
        evidence.append(
            Evidence(
                id=f"log-pattern-{index}",
                source_type="log",
                source_ref=f"log#{signature.template[:40]}#{first}",
                content=(
                    f"pattern: {signature.template}\n"
                    f"occurrences: {_plural(signature.count, 'line')} "
                    f"(after onset: {signature.incident_count}, before: {signature.baseline_count})\n"
                    f"first seen: {first}\n"
                    f"sample: {signature.sample[:1500]}"
                ),
                relevance=0.9 if signature.is_new else 0.7,
            )
        )
    if correlation.report.error_minutes:
        minute, count = correlation.report.error_minutes[0]
        evidence.append(
            Evidence(
                id="log-onset",
                source_type="log",
                source_ref=f"log#{minute.strftime('%H:%M')}",
                content=(
                    f"first error minute {minute.strftime('%Y-%m-%dT%H:%M:%SZ')} "
                    f"with {count} error lines"
                ),
                relevance=1.0,
            )
        )
    for index, marker in enumerate(correlation.deploy_markers[:3], start=1):
        evidence.append(
            Evidence(
                id=f"log-deploy-{index}",
                source_type="log",
                source_ref="log#deploy",
                content=marker.raw,
                relevance=0.8,
            )
        )
    return evidence


def _evidence_from_changes(correlation: Correlation) -> list[Evidence]:
    evidence: list[Evidence] = []
    for index, suspect in enumerate(correlation.suspects[:3], start=1):
        commit = suspect.commit
        evidence.append(
            Evidence(
                id=f"change-{index}",
                source_type="github_commit",
                source_ref=commit.url or commit.sha,
                content=(
                    f"commit {commit.sha}\n"
                    f"message: {commit.message}\n"
                    f"committed: {commit.committed_at.isoformat() if commit.committed_at else 'unknown'}\n"
                    f"files: {', '.join(commit.files[:20]) or 'not available'}\n"
                    f"minutes before onset: {suspect.minutes_before_onset}"
                ),
                relevance=round(max(0.3, suspect.score), 2),
            )
        )
        if commit.patch:
            evidence.append(
                Evidence(
                    id=f"diff-{index}",
                    source_type="github_diff",
                    source_ref=commit.sha,
                    content=commit.patch[:12_000],
                    relevance=round(max(0.3, suspect.score), 2),
                )
            )
    return evidence


def _hypotheses(correlation: Correlation) -> list[Hypothesis]:
    hypotheses: list[Hypothesis] = []
    for index, suspect in enumerate(correlation.suspects[:3], start=1):
        if suspect.minutes_before_onset is not None and suspect.minutes_before_onset < 0:
            continue
        title = f"{suspect.commit.sha[:7]} introduced the failure"
        explanation = " ".join(suspect.reasons) or "ranked on timing alone"
        hypotheses.append(
            Hypothesis(
                title=title,
                explanation=explanation,
                supporting_evidence_ids=[f"change-{index}"]
                + ([f"diff-{index}"] if suspect.commit.patch else [])
                + ["log-onset"],
                contradicting_evidence_ids=[],
                confidence=round(min(0.9, max(0.1, suspect.score)), 2),
            )
        )
    if correlation.report.novel:
        hypotheses.append(
            Hypothesis(
                title="A new failure mode appeared at onset",
                explanation=(
                    "The log contains patterns that do not appear before onset, which means the "
                    "service began doing something it had not been doing."
                ),
                supporting_evidence_ids=["log-pattern-1", "log-onset"],
                confidence=0.6,
            )
        )
    return hypotheses


def _remediation(correlation: Correlation) -> Remediation:
    top = correlation.top
    if top:
        for signal in top.signals:
            if signal.kind in REMEDIATION_BY_SIGNAL:
                summary, rationale = REMEDIATION_BY_SIGNAL[signal.kind]
                return Remediation(
                    summary=summary,
                    rationale=f"{rationale} Signal: {signal.one_line()}.",
                )
        summary, rationale = GENERIC_REMEDIATION
        return Remediation(
            summary=summary.format(sha=top.commit.sha[:7]),
            rationale=rationale,
        )
    return Remediation(
        summary=(
            "Widen the evidence before changing anything: collect the deploy markers and the "
            "change history for the window around onset."
        ),
        rationale="No change can be implicated from the evidence supplied.",
    )


class DeterministicInvestigator:
    """Produce an investigation result from evidence alone."""

    def investigate(
        self,
        request: InvestigationRequest,
        commits: list[ChangeCommit],
        correlation: Correlation | None = None,
    ) -> InvestigationResult:
        correlation = correlation or correlate(request.log_content, commits)
        evidence = _evidence_from_log(correlation) + _evidence_from_changes(correlation)

        limitations = list(correlation.limitations)
        limitations.append(
            "Deterministic correlation: it names the change that best fits the timing and code "
            "evidence and does not prove causation. Confirm with a rollback or a load test."
        )

        return InvestigationResult(
            incident=request.incident,
            summary=_summary(correlation),
            root_cause=correlation.verdict,
            confidence=correlation.confidence,
            hypotheses=_hypotheses(correlation),
            evidence=evidence,
            remediation=_remediation(correlation),
            limitations=limitations,
            mode="deterministic",
            onset=correlation.onset.isoformat() if correlation.onset else None,
            onset_basis=correlation.report.onset_basis,
            timeline=[
                TimelineEvent(
                    at=item["at"],
                    kind=item["kind"],  # type: ignore[arg-type]
                    description=item["description"] or "",
                    evidence_ref=item["evidence_ref"] or "",
                )
                for item in correlation.timeline
            ],
            suspects=[
                SuspectChange(
                    sha=suspect.commit.sha,
                    message=suspect.commit.message,
                    committed_at=(
                        suspect.commit.committed_at.isoformat()
                        if suspect.commit.committed_at
                        else None
                    ),
                    minutes_before_onset=suspect.minutes_before_onset,
                    files=list(suspect.commit.files[:20]),
                    score=suspect.score,
                    reasons=list(suspect.reasons),
                    signals=[signal.one_line() for signal in suspect.signals],
                )
                for suspect in correlation.suspects[:5]
            ],
        )


def _summary(correlation: Correlation) -> str:
    report = correlation.report
    head = report.noise_line
    if correlation.onset:
        head = f"Onset at {correlation.onset.strftime('%H:%M:%SZ')}. " + head
    top = correlation.top
    if top:
        head += (
            f". Most recent suspect: {top.commit.sha[:7]} "
            f"({top.commit.message[:60]}), score {top.score:.2f}"
        )
    return head
