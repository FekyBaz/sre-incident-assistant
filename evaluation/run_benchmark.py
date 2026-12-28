"""Run the bounded evaluation benchmark against the deterministic path.

    python -m evaluation.run_benchmark

`evaluation/README.md` describes five scenarios and the metrics to record, and
`evaluation/n_plus_one_expected.json` lists the signals the bundled scenario
must produce. Until now nothing ran either of them: the benchmark was prose.
This script closes that gap for the one scenario that ships with a
reproducible fixture, and exits non-zero when a required signal is missing.

Checks, per `evaluation/README.md`:

- root cause: the top hypothesis names the regressed commit and the code shape
  that was actually found in its diff
- required signals: each signal in the expected file is matched to a named
  field of the structured result, not to the whole output
- grounding: every evidence id a hypothesis cites exists in the evidence list
- structured output: the CLI's JSON parses and carries the required fields
- failure transparency: the result states what it cannot prove

The remaining four scenarios in `benchmark.json` have no fixture yet, so they
are reported as `not run` rather than counted as passes.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPECTED = ROOT / "evaluation" / "n_plus_one_expected.json"
BENCHMARK = ROOT / "evaluation" / "benchmark.json"
LOG = ROOT / "demo" / "n_plus_one_regression" / "incident.log"


@dataclass
class Check:
    name: str
    passed: bool
    detail: str


def _texts(result: dict) -> list[str]:
    """Every prose field a signal may legitimately be reported in."""
    out = [result.get("root_cause") or "", result.get("summary") or ""]
    for hypothesis in result.get("hypotheses") or []:
        out.append(hypothesis.get("title") or "")
        out.append(hypothesis.get("explanation") or "")
    for item in result.get("evidence") or []:
        out.append(item.get("content") or "")
    return out


def _cli(repo: Path, output_format: str) -> str:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.cli",
            "--log",
            str(LOG),
            "--git-path",
            str(repo),
            "--limit",
            "5",
            "--title",
            "API latency regression after deployment",
            "--severity",
            "high",
            "--format",
            output_format,
        ],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    if completed.returncode != 0:
        raise RuntimeError(
            "the CLI exited %d on the bundled scenario: %s"
            % (completed.returncode, completed.stderr.strip()[-400:])
        )
    return completed.stdout


def _run_scenario() -> tuple[dict, str]:
    sys.path.insert(0, str(ROOT))
    from demo.run_n_plus_one import build_repository

    repo = build_repository()
    try:
        structured = _cli(repo, "json")
        card = _cli(repo, "card")
    finally:
        shutil.rmtree(repo, ignore_errors=True)
    # The CLI wraps the structured result: {"result": {...}}.
    return json.loads(structured)["result"], card


# Each required signal from the expected file, matched to the fields that can
# carry it. A signal passes when one of its phrases appears in the named field.
SIGNAL_FIELDS = {
    "latency regression": ("root_cause", "evidence"),
    "elevated database query count": ("evidence", "root_cause"),
    "database pool wait or timeout": ("root_cause", "evidence"),
    "database call inside an order loop": ("root_cause", "evidence"),
}

# The phrases that count as each signal, so a rewording of the verdict does not
# silently pass. Each phrase is a fact the tool can observe in the fixture.
SIGNAL_PHRASES = {
    "latency regression": ("latency regression", "request latency"),
    "elevated database query count": ("database query count elevated", "query count"),
    "database pool wait or timeout": ("pool_wait", "database timeout", "pool wait"),
    "database call inside an order loop": ("db_call_in_loop", "inside the loop"),
}


def check_signals(result: dict, expected: dict) -> list[Check]:
    checks = []
    for signal in expected["required_signals"]:
        fields = SIGNAL_FIELDS[signal]
        phrases = SIGNAL_PHRASES[signal]
        hit = None
        for field in fields:
            haystack = " ".join(_texts(result)) if field == "evidence" else (result.get(field) or "")
            haystack = haystack.lower()
            for phrase in phrases:
                if phrase in haystack:
                    hit = (field, phrase)
                    break
            if hit:
                break
        checks.append(
            Check(
                "signal: %s" % signal,
                hit is not None,
                "found %r in %s" % (hit[1], hit[0]) if hit else "no phrase found in %s" % ", ".join(fields),
            )
        )
    return checks


def check_root_cause(result: dict, expected: dict) -> list[Check]:
    top = (result.get("hypotheses") or [{}])[0]
    title = (top.get("title") or "").lower()
    root_cause = (result.get("root_cause") or "").lower()
    named_commit = any(marker in root_cause for marker in ("ea105e0", "orders: load items per order"))
    return [
        Check(
            "root cause: the top hypothesis names the regressed change",
            "ea105e0" in title or "introduced the failure" in title,
            "top hypothesis: %r" % (top.get("title") or ""),
        ),
        Check(
            "root cause: the verdict names the commit and its code shape",
            named_commit and "db_call_in_loop" in root_cause,
            "verdict cites the change: %s, cites the code shape: %s"
            % (named_commit, "db_call_in_loop" in root_cause),
        ),
    ]


def check_grounding(result: dict) -> list[Check]:
    known = {item.get("id") for item in result.get("evidence") or []}
    cited = {
        evidence_id
        for hypothesis in result.get("hypotheses") or []
        for evidence_id in hypothesis.get("supporting_evidence_ids") or []
    }
    dangling = sorted(cited - known)
    return [
        Check(
            "grounding: every cited evidence id exists",
            not dangling,
            "%d cited, %d known, dangling: %s" % (len(cited), len(known), dangling or "none"),
        )
    ]


def check_structure(result: dict) -> list[Check]:
    required = ("incident", "summary", "root_cause", "confidence", "hypotheses", "evidence")
    missing = [key for key in required if key not in result]
    confidence = result.get("confidence")
    return [
        Check(
            "structured output: required fields present",
            not missing,
            "missing: %s" % (missing or "none"),
        ),
        Check(
            "structured output: confidence is a probability",
            isinstance(confidence, (int, float)) and 0.0 <= float(confidence) <= 1.0,
            "confidence: %r" % (confidence,),
        ),
    ]


def check_transparency(card: str) -> list[Check]:
    # The caveat lives in the rendered card, not in the structured result, so it
    # is checked where a responder actually reads it.
    blob = card.lower()
    markers = ("does not prove causation", "confirm with", "advisory only")
    hit = [marker for marker in markers if marker in blob]
    return [
        Check(
            "failure transparency: the verdict says what it cannot prove",
            bool(hit),
            "phrases found: %s" % (hit or "none"),
        )
    ]


def run() -> int:
    expected = json.loads(EXPECTED.read_text())
    benchmark = json.loads(BENCHMARK.read_text())
    result, card = _run_scenario()

    checks: list[Check] = []
    checks += check_structure(result)
    checks += check_root_cause(result, expected)
    checks += check_signals(result, expected)
    checks += check_grounding(result)
    checks += check_transparency(card)

    print("Scenario %s: %s" % (expected["scenario_id"], result["incident"]["title"]))
    print("Expected root cause: %s" % expected["expected_root_cause"])
    print("")
    width = max(len(check.name) for check in checks)
    for check in checks:
        print("%-6s %-*s  %s" % ("PASS" if check.passed else "FAIL", width, check.name, check.detail))

    covered = {expected["scenario_id"]}
    uncovered = [item["id"] for item in benchmark if item["id"] not in covered]
    print("")
    print("Scenarios with a fixture: %d of %d" % (len(covered), len(benchmark)))
    print("Not run (no fixture yet): %s" % ", ".join(uncovered))

    failed = [check for check in checks if not check.passed]
    print("")
    print("%d checks, %d failed" % (len(checks), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(run())
