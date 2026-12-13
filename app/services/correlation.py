"""Change-to-onset correlation.

The product question at 03:00 is not "summarise these logs".  It is:

    something broke at 10:05:47Z; what changed just before that, and which line
    of it is the likely cause?

This module answers that with arithmetic, not with a language model: it finds
the onset minute, lines it up against the change timeline, scores each change on
timing, file overlap and code shape, and states a verdict with a confidence that
reflects how many of those checks actually passed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.tools.changes import ChangeCommit
from app.tools.diff_signals import DiffSignal, analyze_patch, summarize
from app.tools.log_signatures import Signature, SignatureReport, analyze_signatures

_DEPLOY_MARKER = re.compile(
    r"\b(deploy(?:ment|ed)?|rolled out|rollout|release(?:d)?|restart(?:ed)?|"
    r"new version|upgrade(?:d)?)\b",
    re.IGNORECASE,
)
_VERSION = re.compile(r"\b(?:version|release|tag|build)[=: ]+([\w.\-]+)", re.IGNORECASE)
_IDENTIFIER = re.compile(
    r"\b(?:route|path|service|endpoint|handler|file|module|component|controller|"
    r"class|function|table|queue|topic)[=: ]+([\w./\-]+)"
)
_FILE_MENTION = re.compile(r"\b[\w/\-]+\.(?:py|js|ts|go|rb|java|kt|php|rs|sql|ya?ml|json)\b")

_CONFIDENCE_CAP = 0.85


@dataclass(frozen=True)
class DeployMarker:
    at: datetime | None
    version: str | None
    raw: str


@dataclass(frozen=True)
class Suspect:
    commit: ChangeCommit
    score: float
    minutes_before_onset: float | None
    reasons: tuple[str, ...]
    signals: tuple[DiffSignal, ...]


@dataclass
class Correlation:
    report: SignatureReport
    commits: list[ChangeCommit]
    deploy_markers: list[DeployMarker]
    suspects: list[Suspect]
    timeline: list[dict[str, str | None]]
    verdict: str
    confidence: float
    limitations: list[str] = field(default_factory=list)
    log_identifiers: tuple[str, ...] = ()

    @property
    def onset(self) -> datetime | None:
        return self.report.onset

    @property
    def top(self) -> Suspect | None:
        return self.suspects[0] if self.suspects else None

    @property
    def new_signatures(self) -> list[Signature]:
        return self.report.novel

    def findings(self) -> list[tuple[str, str]]:
        """Every machine-established fact, with a stable id the narrator must cite."""
        findings: list[tuple[str, str]] = []
        if self.onset:
            findings.append(
                (
                    "finding-onset",
                    f"The incident onset is {_iso(self.onset)} ({self.report.onset_basis}).",
                )
            )
        for index, marker in enumerate(self.deploy_markers, start=1):
            findings.append(
                (
                    f"finding-deploy-{index}",
                    f"A deployment marker appears at {_iso(marker.at)}"
                    + (f" with version {marker.version}" if marker.version else "")
                    + f": {marker.raw[:160]}",
                )
            )
        for index, suspect in enumerate(self.suspects, start=1):
            findings.append(
                (
                    f"finding-change-{index}",
                    f"Change {suspect.commit.sha[:12]} \"{suspect.commit.message}\" was committed at "
                    f"{_iso(suspect.commit.committed_at)}"
                    + (
                        f", {suspect.minutes_before_onset:.0f} minutes before onset"
                        if suspect.minutes_before_onset is not None
                        else ""
                    )
                    + f", touching {', '.join(suspect.commit.files[:5]) or 'no listed files'}.",
                )
            )
            for signal in suspect.signals:
                findings.append((f"finding-signal-{index}-{signal.kind}", signal.one_line()))
        for index, signature in enumerate(self.report.top(5), start=1):
            label = "new at onset" if signature.is_new else "present"
            findings.append(
                (
                    f"finding-signature-{index}",
                    f"Pattern `{signature.template}` occurred {signature.count} times and was {label}.",
                )
            )
        findings.append(("finding-noise", self.report.noise_line))
        return findings


def _iso(value: datetime | None) -> str:
    if value is None:
        return "unknown"
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def extract_deploy_markers(report: SignatureReport, content: str) -> list[DeployMarker]:
    """Find deploy/release/restart lines in the log, with any version string."""
    from app.tools.log_signatures import parse_records

    records, _, _ = parse_records(content)
    markers: list[DeployMarker] = []
    for record in records:
        if not _DEPLOY_MARKER.search(record.raw):
            continue
        version_match = _VERSION.search(record.raw)
        markers.append(
            DeployMarker(
                at=record.ts,
                version=version_match.group(1) if version_match else None,
                raw=record.raw[:300],
            )
        )
    return markers[:20]


def extract_identifiers(report: SignatureReport) -> tuple[str, ...]:
    """Names the log uses for components: routes, services, files, tables."""
    found: set[str] = set()
    for signature in report.signatures:
        for match in _IDENTIFIER.finditer(signature.template):
            found.add(match.group(1).strip().lower())
        for match in _FILE_MENTION.finditer(signature.template):
            found.add(match.group(0).strip().lower())
    return tuple(sorted(item for item in found if len(item) >= 3))


def _overlap(files: tuple[str, ...], identifiers: tuple[str, ...]) -> list[str]:
    hits: list[str] = []
    for path in files:
        lowered = path.lower()
        stem = lowered.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        for identifier in identifiers:
            ident = identifier.strip("/").lower()
            ident_stem = ident.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            if not ident_stem or len(ident_stem) < 4:
                continue
            if lowered.endswith(ident) or ident.endswith(lowered):
                hits.append(path)
                break
            if ident_stem == stem:
                hits.append(path)
                break
    return sorted(set(hits))


def _temporal_weight(minutes: float | None) -> float:
    if minutes is None:
        return 0.15
    if minutes < 0:
        return 0.05  # committed after onset: cannot have caused it
    if minutes <= 15:
        return 1.0
    if minutes <= 60:
        return 0.85
    if minutes <= 6 * 60:
        return 0.55
    if minutes <= 24 * 60:
        return 0.25
    return 0.1


def _score_commit(
    commit: ChangeCommit,
    onset: datetime | None,
    identifiers: tuple[str, ...],
    deploy_markers: list[DeployMarker],
) -> Suspect:
    reasons: list[str] = []
    minutes: float | None = None
    if onset and commit.committed_at:
        minutes = (onset - commit.committed_at).total_seconds() / 60
        if minutes >= 0:
            reasons.append(f"committed {_human_delta(minutes)} before onset")
        else:
            reasons.append(f"committed {_human_delta(-minutes)} after onset")

    temporal = _temporal_weight(minutes)
    score = 0.45 * temporal

    hits = _overlap(commit.files, identifiers)
    if hits:
        score += 0.2
        reasons.append(f"touches {', '.join(hits[:3])}, which the failing log names")

    signals: tuple[DiffSignal, ...] = tuple(analyze_patch(commit.patch)) if commit.patch else ()
    if signals:
        signal_weight = min(0.35, sum(signal.weight for signal in signals))
        score += signal_weight
        reasons.append(summarize(list(signals), limit=2))

    if any(
        marker.at and commit.committed_at and abs((marker.at - commit.committed_at).total_seconds()) <= 120
        for marker in deploy_markers
    ):
        score += 0.1
        reasons.append("matches a deployment marker in the log to within two minutes")
    elif deploy_markers and minutes is not None and 0 <= minutes <= 60:
        score += 0.05
        reasons.append("sits in the deploy window the log marks")

    if not commit.files:
        score *= 0.9

    return Suspect(
        commit=commit,
        score=round(min(1.0, score), 3),
        minutes_before_onset=round(minutes, 1) if minutes is not None else None,
        reasons=tuple(reasons),
        signals=signals,
    )


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _human_delta(minutes: float) -> str:
    if minutes < 1:
        return f"{minutes * 60:.0f}s"
    if minutes < 90:
        return f"{minutes:.0f} min"
    if minutes < 48 * 60:
        return f"{minutes / 60:.1f} h"
    return f"{minutes / 1440:.1f} days"


def correlate(log_content: str, commits: list[ChangeCommit]) -> Correlation:
    report = analyze_signatures(log_content)
    deploy_markers = extract_deploy_markers(report, log_content)
    identifiers = extract_identifiers(report)

    suspects = [
        _score_commit(commit, report.onset, identifiers, deploy_markers) for commit in commits
    ]
    suspects.sort(key=lambda s: s.score, reverse=True)

    limitations: list[str] = []
    if report.onset is None:
        limitations.append(
            "No onset could be established: the log has no error or warning lines with timestamps."
        )
    if report.onset and not report.has_baseline:
        limitations.append(
            "The log starts at or after onset, so there is no quiet baseline to compare against."
        )
    if report.untimed_records:
        limitations.append(
            f"{report.untimed_records} log lines had no parseable timestamp and were clustered only."
        )
    if not commits:
        limitations.append("No change history was supplied, so no change can be implicated.")
    if report.onset and commits and all(
        s.minutes_before_onset is None or s.minutes_before_onset < 0 for s in suspects
    ):
        limitations.append(
            "Every supplied change is later than onset; nothing in this history can explain the incident."
        )
    if commits and not any(commit.patch for commit in commits):
        limitations.append(
            "No commit patches were available, so code shape could not be inspected."
        )
    for warning in report.warnings:
        limitations.append(warning)

    timeline: list[dict[str, str | None]] = []
    for marker in deploy_markers:
        timeline.append(
            {
                "at": _iso(marker.at),
                "kind": "deploy",
                "description": "deployment marker"
                + (f" {marker.version}" if marker.version else ""),
                "evidence_ref": "log",
            }
        )
    for commit in commits:
        timeline.append(
            {
                "at": _iso(commit.committed_at),
                "kind": "change",
                "description": f"{commit.sha[:7]} {commit.message[:80]}",
                "evidence_ref": commit.url or commit.sha,
            }
        )
    if report.onset:
        timeline.append(
            {
                "at": _iso(report.onset),
                "kind": "onset",
                "description": f"onset ({report.onset_basis})",
                "evidence_ref": "log",
            }
        )
    for signature in report.novel[:3]:
        timeline.append(
            {
                "at": _iso(signature.first_seen),
                "kind": "signature",
                "description": f"new pattern: {signature.template[:100]}",
                "evidence_ref": "log",
            }
        )
    timeline.sort(key=lambda item: item["at"] or "")

    verdict = _verdict(report, suspects, deploy_markers, commits)
    confidence = _confidence(report, suspects, deploy_markers, commits)

    return Correlation(
        report=report,
        commits=commits,
        deploy_markers=deploy_markers,
        suspects=suspects,
        timeline=timeline,
        verdict=verdict,
        confidence=confidence,
        limitations=limitations,
        log_identifiers=identifiers,
    )


def _verdict(
    report: SignatureReport,
    suspects: list[Suspect],
    deploy_markers: list[DeployMarker],
    commits: list[ChangeCommit],
) -> str:
    parts: list[str] = []
    if report.onset:
        parts.append(f"Onset at {_iso(report.onset)} ({report.onset_basis}).")
    else:
        parts.append("Onset could not be established from the log.")

    top = suspects[0] if suspects else None
    if top and top.minutes_before_onset is not None and top.minutes_before_onset >= 0:
        files = ", ".join(top.commit.files[:3]) or "no listed files"
        parts.append(
            f"The change most consistent with the evidence is {top.commit.sha[:7]} "
            f"\"{top.commit.message}\", committed {_human_delta(top.minutes_before_onset)} "
            f"before onset and touching {files}."
        )
        if top.signals:
            parts.append(f"In that diff: {summarize(list(top.signals), limit=2)}.")
    elif commits:
        parts.append(
            "No supplied change precedes onset, so the evidence does not support a change-caused incident."
        )
    else:
        parts.append("No change history was supplied.")

    if report.novel:
        first = report.novel[0]
        parts.append(
            f"The pattern that appears with the incident is `{first.template}` "
            f"({_plural(first.count, 'occurrence')}, first at {_iso(first.first_seen)})."
        )
    elif report.spiking:
        first = report.spiking[0]
        parts.append(
            f"The pattern that rises with the incident is `{first.template}` "
            f"({first.incident_count} occurrences after onset)."
        )
    else:
        parts.append("No new log pattern appears at onset, so the log gives no signature to work from.")

    if deploy_markers:
        marker = deploy_markers[-1]
        parts.append(
            f"The log marks a deployment at {_iso(marker.at)}"
            + (f" (version {marker.version})" if marker.version else "")
            + "."
        )
    return " ".join(parts)


def _confidence(
    report: SignatureReport,
    suspects: list[Suspect],
    deploy_markers: list[DeployMarker],
    commits: list[ChangeCommit],
) -> float:
    score = 0.1
    if report.onset:
        score += 0.2
    top = suspects[0] if suspects else None
    if top and top.minutes_before_onset is not None and 0 <= top.minutes_before_onset <= 60:
        score += 0.25
    elif top and top.minutes_before_onset is not None and top.minutes_before_onset >= 0:
        score += 0.1
    if top and top.signals:
        score += 0.2
    if report.novel:
        score += 0.1
    if deploy_markers:
        score += 0.05
    if not commits:
        score = min(score, 0.3)
    return round(min(_CONFIDENCE_CAP, score), 2)


def window_since(onset: datetime | None, hours: float = 6.0) -> datetime | None:
    if onset is None:
        return None
    return onset - timedelta(hours=hours)
