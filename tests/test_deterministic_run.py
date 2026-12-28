"""The deterministic run the UI calls is the same one the CLI calls."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.models.investigation import InvestigationRequest  # noqa: E402
from app.services.deterministic_run import (  # noqa: E402
    commits_from_local,
    run_deterministic,
)

LOG = ROOT / "demo" / "n_plus_one_regression" / "incident.log"


@pytest.fixture(scope="module")
def scenario():
    from demo.run_n_plus_one import build_repository

    repo = build_repository()
    try:
        commits = commits_from_local(str(repo), limit=5)
        request = InvestigationRequest(
            incident={
                "title": "API latency regression after deployment",
                "description": "Latency rose after the deployment.",
                "severity": "high",
            },
            log_content=LOG.read_text(),
        )
        yield commits, run_deterministic(request, commits)
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def test_local_commits_carry_their_patches(scenario):
    commits, _run = scenario
    assert commits, "no commits were read from the checkout"
    assert all(commit.patch for commit in commits), "a commit came back without its patch"


def test_result_is_deterministic_and_grounded(scenario):
    _commits, run = scenario
    assert run.result.mode == "deterministic"
    known = {item.id for item in run.result.evidence}
    cited = {
        evidence_id
        for hypothesis in run.result.hypotheses
        for evidence_id in hypothesis.supporting_evidence_ids
    }
    assert cited <= known, "a hypothesis cites evidence that does not exist"


def test_card_leads_with_the_verdict_and_the_caveat(scenario):
    _commits, run = scenario
    card = run.card
    assert card.startswith("INCIDENT CARD")
    assert "deterministic, no model used" in card
    assert "does not prove causation" in card


def test_findings_have_stable_ids(scenario):
    _commits, run = scenario
    findings = run.findings()
    assert findings, "the run produced no findings"
    assert all(finding_id.startswith("finding-") for finding_id, _ in findings)
