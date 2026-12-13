"""The 03:00 card.

One screen, no scrolling, no prose: the onset, the change that precedes it, the
pattern that appeared, how much noise was cut, and the next five minutes.  If a
responder reads nothing else, they read this.
"""

from __future__ import annotations

import textwrap

from app.models.incident import InvestigationResult
from app.services.correlation import Correlation
from app.services.narrator import NarratedAnalysis

WIDTH = 78


def _rule() -> str:
    return "-" * WIDTH


def _block(label: str, value: str, indent: str = "  ") -> list[str]:
    lines = textwrap.wrap(value, width=WIDTH - len(indent), break_long_words=False) or [""]
    out = [f"{label}" if label else ""]
    out.extend(f"{indent}{line}" for line in lines)
    return out


def render_incident_card(
    result: InvestigationResult,
    correlation: Correlation | None = None,
    narration: NarratedAnalysis | None = None,
) -> str:
    lines: list[str] = []
    title = result.incident.title
    header = f"INCIDENT CARD  |  {result.incident.severity.upper()}  |  {title}"
    lines.append(header[:WIDTH])
    lines.append("=" * WIDTH)

    lines.extend(_block("VERDICT", result.root_cause))
    lines.append("")

    mode = {
        "deterministic": "deterministic, no model used",
        "narrated": "deterministic + model narration",
        "llm": "model-generated",
    }.get(result.mode, result.mode)
    lines.append(f"CONFIDENCE  {result.confidence:.0%}  |  {mode}  |  {len(result.evidence)} evidence items")
    lines.append("")

    onset = _stamp(result.onset)
    basis = result.onset_basis or ""
    lines.append(f"ONSET  {onset}")
    if basis:
        lines.extend(f"       {line}" for line in textwrap.wrap(basis, width=WIDTH - 7))
    lines.append("")

    if result.suspects:
        top = result.suspects[0]
        when = (
            f"{top.minutes_before_onset:.0f} min before onset"
            if top.minutes_before_onset is not None
            else "time unknown"
        )
        lines.append("CHANGE BEFORE ONSET")
        lines.append(f"  {top.sha[:7]}  {top.message[:58]}  ({when})")
        if top.files:
            lines.append(f"  files: {', '.join(top.files[:4])}"[:WIDTH])
        for signal in top.signals[:3]:
            for index, wrapped in enumerate(textwrap.wrap(signal, width=WIDTH - 4)):
                lines.append(("  * " if index == 0 else "    ") + wrapped)
        lines.append("")
        if len(result.suspects) > 1:
            lines.append("OTHER SUSPECTS")
            for suspect in result.suspects[1:4]:
                minutes = (
                    f"{suspect.minutes_before_onset:.0f}m"
                    if suspect.minutes_before_onset is not None
                    else "?"
                )
                lines.append(
                    f"  {suspect.score:.2f}  {suspect.sha[:7]}  {minutes:>6}  {suspect.message[:48]}"
                )
            lines.append("")
    else:
        lines.append("CHANGE BEFORE ONSET  none supplied")
        lines.append("")

    if correlation is not None:
        lines.extend(_block("NOISE", correlation.report.noise_line))
        lines.append("")
        lines.append("TOP PATTERNS")
        for signature in correlation.report.top(5):
            flag = "NEW" if signature.is_new else ("SPIKE" if signature.is_spiking else "")
            body = f"{signature.count:>5}x {flag:<5} {signature.template}"
            for index, wrapped in enumerate(textwrap.wrap(body, width=WIDTH - 2)):
                lines.append(("  " if index == 0 else "    ") + wrapped)
        lines.append("")

    if narration is not None:
        lines.extend(_block("WHAT THE MODEL ADDS (grounded)", narration.narrative))
        lines.append("")

    steps = _next_steps(result)
    if steps:
        lines.append("NEXT FIVE MINUTES")
        for index, step in enumerate(steps, start=1):
            for position, wrapped in enumerate(textwrap.wrap(step, width=WIDTH - 5)):
                prefix = f"  {index}. " if position == 0 else "     "
                lines.append(prefix + wrapped)
        lines.append("")

    if result.timeline:
        lines.append("TIMELINE")
        for event in result.timeline[:8]:
            stamp = (event.at or "")[11:19] or "--:--:--"
            lines.append(f"  {stamp}  {event.kind:<9} {event.description[:56]}")
        lines.append("")

    if result.limitations:
        lines.append("READ WITH")
        for limitation in result.limitations[:4]:
            for index, wrapped in enumerate(textwrap.wrap(limitation, width=WIDTH - 4)):
                lines.append(("  - " if index == 0 else "    ") + wrapped)
        lines.append("")

    lines.append(_rule())
    lines.append("  advisory only: no production change is applied by this tool")
    return "\n".join(lines)


def _stamp(value: str | None) -> str:
    if not value:
        return "unknown"
    return value.replace("T", " ")[:16] + "Z"


def _next_steps(result: InvestigationResult) -> list[str]:
    steps: list[str] = []
    if result.remediation.summary:
        steps.append(result.remediation.summary)
    top = result.suspects[0] if result.suspects else None
    if top and "roll" not in result.remediation.summary.lower():
        steps.append(
            f"Confirm the correlation before changing anything: roll {top.sha[:7]} back on one "
            "instance and watch the failing pattern for two minutes."
        )
    if result.onset:
        steps.append(
            f"Record the onset time {_stamp(result.onset)} in the incident channel; every later timeline "
            "question hangs off it."
        )
    if result.limitations:
        steps.append("Close the first gap under READ WITH before you trust the verdict.")
    return steps
