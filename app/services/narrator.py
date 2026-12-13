"""Optional model narration over facts the machine already established.

The model is not asked what happened.  It is handed a numbered list of findings
that were computed from the log and the change history, and asked to explain them
to a human.  Two checks keep it honest:

* every finding it cites must exist;
* every number it writes must appear in the findings text.

A narration that fails either check is rejected rather than shown.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import BaseModel, Field

from app.services.correlation import Correlation
from app.services.llm import LLMService

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


class NarrationRejected(RuntimeError):
    """Raised when a model narration is not grounded in the computed findings."""


class NarratedAnalysis(BaseModel):
    headline: str = Field(description="One sentence a responder can read at 03:00.")
    narrative: str = Field(description="At most 120 words explaining the findings.")
    cited_finding_ids: list[str] = Field(
        default_factory=list,
        description="IDs of the findings this narrative relies on.",
    )
    open_questions: list[str] = Field(default_factory=list)


def _normalise_numbers(text: str) -> set[str]:
    return {match.group(0).replace(",", "") for match in _NUMBER.finditer(text)}


def ungrounded_numbers(narrative: str, findings_text: str) -> list[str]:
    allowed = _normalise_numbers(findings_text)
    written = _normalise_numbers(narrative)
    return sorted(written - allowed)


def build_prompt(correlation: Correlation) -> str:
    findings = correlation.findings()
    listing = "\n".join(f"[{finding_id}] {text}" for finding_id, text in findings)
    return f"""You are explaining an incident to an on-call engineer who has 30 seconds.

Everything below was computed from the log and the change history. You did not
gather it and you may not add to it.

Findings:
{listing}

Rules:
1. Explain only these findings. Do not introduce a cause, a metric, a file, a
   person or an event that is not in them.
2. Every number you write must appear above, character for character.
3. Cite the finding IDs you used in cited_finding_ids. Cite at least one.
4. If the findings do not establish a cause, say what is missing instead of
   guessing. Put those in open_questions.
5. No recommendations that touch production systems.
"""


def narrate(correlation: Correlation, llm_service: LLMService) -> NarratedAnalysis:
    narration = llm_service.generate_structured(build_prompt(correlation), NarratedAnalysis)
    valid_ids = {finding_id for finding_id, _ in correlation.findings()}
    cited = set(narration.cited_finding_ids)
    if not cited:
        raise NarrationRejected("Narration cited no findings.")
    unknown = cited - valid_ids
    if unknown:
        raise NarrationRejected(f"Narration cited findings that do not exist: {sorted(unknown)}")
    findings_text = " ".join(text for _, text in correlation.findings())
    invented = ungrounded_numbers(narration.narrative, findings_text)
    if invented:
        raise NarrationRejected(f"Narration used numbers not present in the findings: {invented}")
    return narration


@dataclass(frozen=True)
class NarrationOutcome:
    narration: NarratedAnalysis | None
    rejected_because: str | None = None
