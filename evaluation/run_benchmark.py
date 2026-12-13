"""Run the bounded evaluation benchmark against the deterministic path.

    python -m evaluation.run_benchmark

`evaluation/README.md` describes five scenarios and the metrics to record, and
`evaluation/benchmark.json` lists them. Until now nothing ran any of it: the
benchmark was prose.

A scenario is runnable when it has a fixture directory under
`evaluation/scenarios/<id>/`:

    incident.log            the log the responder would have
    before.py               the service as it was
    after.py                the service after the change
    scenario.json           titles, commit messages and the required signals

The runner builds a throwaway git repository from before.py and after.py, runs
the CLI against it twice (JSON and card), and checks the result. A scenario in
`benchmark.json` with no fixture is reported as `not run` and never counted as
a pass.

Exit code is 1 when any check fails, so it works as a gate.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BENCHMARK = ROOT / "evaluation" / "benchmark.json"
SCENARIO_ROOT = ROOT / "evaluation" / "scenarios"

# The bundled demo predates the fixture layout, so it is described here and
# reads its files from demo/ rather than being moved.
BUILTIN = {
    "id": "n-plus-one-query",
    "title": "API latency regression after deployment",
    "base_commit_message": "orders: batch fetch items for the order list",
    "regressed_commit_message": "orders: load items per order",
    "log": ROOT / "demo" / "n_plus_one_regression" / "incident.log",
    "before_source": (
        '"""Orders endpoint, before the regression."""\n'
        "\n"
        "\n"
        "def get_orders_with_items(db, order_ids):\n"
        "    orders = db.fetch_orders(order_ids)\n"
        "    items_by_order = db.fetch_items_for_orders(order_ids)\n"
        "    for order in orders:\n"
        '        order["items"] = items_by_order.get(order["id"], [])\n'
        "    return orders\n"
    ),
    "after": ROOT / "demo" / "n_plus_one_regression" / "app.py",
    "expected_root_cause": "N+1 database query introduced by a recent application change.",
    "required_signals": [
        {
            "name": "latency regression",
            "fields": ["root_cause", "evidence"],
            "any_of": ["latency regression", "request latency"],
        },
        {
            "name": "elevated database query count",
            "fields": ["evidence", "root_cause"],
            "any_of": ["database query count elevated", "query count"],
        },
        {
            "name": "database pool wait or timeout",
            "fields": ["root_cause", "evidence"],
            "any_of": ["pool_wait", "database timeout", "pool wait"],
        },
        {
            "name": "database call inside an order loop",
            "fields": ["root_cause", "evidence"],
            "any_of": ["db_call_in_loop", "inside the loop"],
        },
    ],
}


@dataclass
class Check:
    name: str
    passed: bool
    detail: str


def _git(repo: Path, *args: str, when: str | None = None) -> None:
    env = dict(os.environ)
    if when:
        env["GIT_AUTHOR_DATE"] = when
        env["GIT_COMMITTER_DATE"] = when
    env.setdefault("GIT_AUTHOR_NAME", "benchmark")
    env.setdefault("GIT_AUTHOR_EMAIL", "benchmark@example.com")
    env.setdefault("GIT_COMMITTER_NAME", "benchmark")
    env.setdefault("GIT_COMMITTER_EMAIL", "benchmark@example.com")
    subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env
    )


def _write_tree(repo: Path, files: dict, default: Path) -> None:
    """Write a commit's files into the repository."""
    if not files:
        (repo / "app.py").write_text(default.read_text())
        return
    for name, source in files.items():
        (repo / name).write_text(Path(source).read_text())


def build_repository(scenario: dict) -> Path:
    repo = Path(tempfile.mkdtemp(prefix="sre-bench-"))
    _git(repo, "init", "-q")
    before = scenario.get("before_source")
    if before:
        (repo / "app.py").write_text(before)
    else:
        _write_tree(repo, scenario.get("before_files"), Path(scenario["before"]))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", scenario["base_commit_message"], when="2026-10-04T09:52:00+00:00")
    _write_tree(repo, scenario.get("after_files"), Path(scenario["after"]))
    _git(repo, "add", "-A")
    _git(
        repo,
        "commit",
        "-qm",
        scenario["regressed_commit_message"],
        when="2026-10-04T09:58:30+00:00",
    )
    return repo


def run_cli(scenario: dict, repo: Path, output_format: str) -> str:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.cli",
            "--log",
            str(scenario["log"]),
            "--git-path",
            str(repo),
            "--limit",
            "5",
            "--title",
            scenario["title"],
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
            "%s: the CLI exited %d: %s"
            % (scenario["id"], completed.returncode, completed.stderr.strip()[-400:])
        )
    return completed.stdout


def run_scenario(scenario: dict) -> tuple[dict, str]:
    repo = build_repository(scenario)
    try:
        structured = run_cli(scenario, repo, "json")
        card = run_cli(scenario, repo, "card")
    finally:
        shutil.rmtree(repo, ignore_errors=True)
    return json.loads(structured)["result"], card


def _texts(result: dict) -> list[str]:
    out = [result.get("root_cause") or "", result.get("summary") or ""]
    for hypothesis in result.get("hypotheses") or []:
        out.append(hypothesis.get("title") or "")
        out.append(hypothesis.get("explanation") or "")
    for item in result.get("evidence") or []:
        out.append(item.get("content") or "")
    return out


def check_structure(result: dict) -> list[Check]:
    required = ("incident", "summary", "root_cause", "confidence", "hypotheses", "evidence")
    missing = [key for key in required if key not in result]
    confidence = result.get("confidence")
    return [
        Check("structured output: required fields present", not missing, "missing: %s" % (missing or "none")),
        Check(
            "structured output: confidence is a probability",
            isinstance(confidence, (int, float)) and 0.0 <= float(confidence) <= 1.0,
            "confidence: %r" % (confidence,),
        ),
    ]


def check_root_cause(result: dict, scenario: dict) -> list[Check]:
    top = (result.get("hypotheses") or [{}])[0]
    title = (top.get("title") or "").lower()
    root_cause = (result.get("root_cause") or "").lower()
    message = scenario["regressed_commit_message"].lower()
    return [
        Check(
            "root cause: the top hypothesis is the regressed change",
            "introduced the failure" in title,
            "top hypothesis: %r" % (top.get("title") or ""),
        ),
        Check(
            "root cause: the verdict names the regressed change",
            message in root_cause,
            "verdict cites %r: %s" % (scenario["regressed_commit_message"], message in root_cause),
        ),
    ]


def check_signals(result: dict, scenario: dict) -> list[Check]:
    checks = []
    for signal in scenario["required_signals"]:
        hit = None
        for field in signal["fields"]:
            haystack = (
                " ".join(_texts(result)) if field == "evidence" else (result.get(field) or "")
            ).lower()
            for phrase in signal["any_of"]:
                if phrase.lower() in haystack:
                    hit = (field, phrase)
                    break
            if hit:
                break
        checks.append(
            Check(
                "signal: %s" % signal["name"],
                hit is not None,
                "found %r in %s" % (hit[1], hit[0])
                if hit
                else "none of %s in %s" % (signal["any_of"], ", ".join(signal["fields"])),
            )
        )
    return checks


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


def check_transparency(card: str) -> list[Check]:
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


def load_scenarios() -> list[dict]:
    scenarios = [BUILTIN]
    for directory in sorted(SCENARIO_ROOT.glob("*/")):
        config = directory / "scenario.json"
        if not config.exists():
            continue
        scenario = json.loads(config.read_text())
        for key in ("before_files", "after_files"):
            if key in scenario:
                scenario[key] = {
                    name: str(directory / source)
                    for name, source in scenario[key].items()
                }
        scenario["log"] = directory / "incident.log"
        scenario["before"] = directory / "before.py"
        scenario["after"] = directory / "after.py"
        scenarios.append(scenario)
    return scenarios


def run() -> int:
    benchmark = json.loads(BENCHMARK.read_text())
    scenarios = load_scenarios()
    covered = {scenario["id"] for scenario in scenarios}
    uncovered = [item["id"] for item in benchmark if item["id"] not in covered]

    failures = 0
    for scenario in scenarios:
        result, card = run_scenario(scenario)
        checks: list[Check] = []
        checks += check_structure(result)
        checks += check_root_cause(result, scenario)
        checks += check_signals(result, scenario)
        checks += check_grounding(result)
        checks += check_transparency(card)

        print("Scenario %s: %s" % (scenario["id"], scenario["title"]))
        print("Expected root cause: %s" % scenario["expected_root_cause"])
        width = max(len(check.name) for check in checks)
        for check in checks:
            print("%-6s %-*s  %s" % ("PASS" if check.passed else "FAIL", width, check.name, check.detail))
        failed = [check for check in checks if not check.passed]
        failures += len(failed)
        print("")

    print("Scenarios with a fixture: %d of %d" % (len(scenarios), len(benchmark)))
    print("Not run (no fixture yet): %s" % (", ".join(uncovered) or "none"))
    print("")
    print("%d checks failed" % failures)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(run())
