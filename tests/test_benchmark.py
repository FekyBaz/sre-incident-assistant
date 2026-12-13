"""The bundled benchmark scenario is enforced in CI, not only documented."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evaluation.run_benchmark import (  # noqa: E402
    check_grounding,
    check_root_cause,
    check_signals,
    check_structure,
    check_transparency,
    load_scenarios,
    run_scenario,
)

SCENARIOS = {spec["id"]: spec for spec in load_scenarios()}


@pytest.fixture(scope="module", params=sorted(SCENARIOS))
def scenario(request):
    spec = SCENARIOS[request.param]
    result, card = run_scenario(spec)
    return spec, result, card


def test_required_signals_are_reported(scenario):
    spec, result, _card = scenario
    failed = [check.name for check in check_signals(result, spec) if not check.passed]
    assert not failed, "missing required signals: %s" % failed


def test_root_cause_names_the_regressed_change(scenario):
    spec, result, _card = scenario
    failed = [check.name for check in check_root_cause(result, spec) if not check.passed]
    assert not failed, failed


def test_every_cited_evidence_id_exists(scenario):
    _spec, result, _card = scenario
    failed = [check.name for check in check_grounding(result) if not check.passed]
    assert not failed, failed


def test_result_is_structured_and_bounded(scenario):
    _spec, result, _card = scenario
    failed = [check.name for check in check_structure(result) if not check.passed]
    assert not failed, failed


def test_card_states_what_it_cannot_prove(scenario):
    _spec, _result, card = scenario
    failed = [check.name for check in check_transparency(card) if not check.passed]
    assert not failed, failed
