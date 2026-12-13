from pathlib import Path

from app.models.investigation import InvestigationRequest
from app.services.card import render_incident_card
from app.services.deterministic import DeterministicInvestigator
from app.services.narrator import NarratedAnalysis, NarrationRejected, narrate, ungrounded_numbers
from app.tools.changes import LocalGitProvider
from app.tools.log_signatures import analyze_signatures
from demo.run_n_plus_one import build_repository


class GoodNarrator:
    def generate_structured(self, prompt, response_model):
        return NarratedAnalysis(
            headline="The orders change introduced one query per order.",
            narrative="Onset is 10:05 and the change is 6 min earlier.",
            cited_finding_ids=["finding-onset", "finding-change-1"],
            open_questions=[],
        )


class InventiveNarrator:
    def generate_structured(self, prompt, response_model):
        return NarratedAnalysis(
            headline="Database saturation caused by traffic.",
            narrative="Latency rose because traffic tripled to 9000 requests.",
            cited_finding_ids=["finding-imaginary"],
            open_questions=[],
        )


class SilentNarrator:
    def generate_structured(self, prompt, response_model):
        return NarratedAnalysis(headline="Something broke.", narrative="Unclear.")


def _fixture():
    repo = build_repository()
    provider = LocalGitProvider(str(repo))
    commits = [
        type(commit)(
            sha=commit.sha,
            message=commit.message,
            committed_at=commit.committed_at,
            author=commit.author,
            files=commit.files,
            patch=provider.commit_patch(commit.sha),
        )
        for commit in provider.recent_commits(5)
    ]
    request = InvestigationRequest(
        incident={
            "title": "API latency regression after deployment",
            "description": "Latency increased after the latest deployment.",
            "severity": "high",
        },
        log_content=Path("demo/n_plus_one_regression/incident.log").read_text(),
    )
    return repo, commits, request


def test_end_to_end_without_a_model():
    repo, commits, request = _fixture()
    try:
        result = DeterministicInvestigator().investigate(request, commits)
    finally:
        import shutil

        shutil.rmtree(repo, ignore_errors=True)

    assert result.mode == "deterministic"
    assert result.onset is not None
    assert result.confidence >= 0.7
    assert "db_call_in_loop" in result.root_cause
    assert "loop" in result.remediation.summary.lower()
    assert result.suspects and result.suspects[0].files == ["app.py"]
    assert result.timeline

    valid_ids = {item.id for item in result.evidence}
    for hypothesis in result.hypotheses:
        assert set(hypothesis.supporting_evidence_ids) <= valid_ids


def test_card_is_one_screen_and_names_the_facts():
    repo, commits, request = _fixture()
    try:
        from app.services.correlation import correlate

        correlation = correlate(request.log_content, commits)
        result = DeterministicInvestigator().investigate(request, commits, correlation=correlation)
        card = render_incident_card(result, correlation)
    finally:
        import shutil

        shutil.rmtree(repo, ignore_errors=True)

    assert card.startswith("INCIDENT CARD")
    assert "ONSET" in card
    assert "CHANGE BEFORE ONSET" in card
    assert "db_call_in_loop" in card
    assert "NEXT FIVE MINUTES" in card
    assert "deterministic, no model used" in card
    assert all(len(line) <= 80 for line in card.splitlines())


def test_narration_must_cite_real_findings():
    repo, commits, request = _fixture()
    try:
        from app.services.correlation import correlate

        correlation = correlate(request.log_content, commits)
    finally:
        import shutil

        shutil.rmtree(repo, ignore_errors=True)

    good = narrate(correlation, GoodNarrator())
    assert good.cited_finding_ids

    try:
        narrate(correlation, InventiveNarrator())
    except NarrationRejected as exc:
        assert "do not exist" in str(exc)
    else:
        raise AssertionError("expected a narration citing invented findings to be rejected")

    try:
        narrate(correlation, SilentNarrator())
    except NarrationRejected as exc:
        assert "cited no findings" in str(exc)
    else:
        raise AssertionError("expected a narration with no citations to be rejected")


def test_invented_numbers_are_detected():
    findings = "The change was committed 6 min before onset with 1 occurrence."
    assert ungrounded_numbers("Latency rose to 9000 requests.", findings) == ["9000"]
    assert ungrounded_numbers("It was 6 min before onset.", findings) == []


def test_pattern_only_output_needs_no_change_history():
    report = analyze_signatures(Path("demo/n_plus_one_regression/incident.log").read_text())
    assert report.onset is not None
    assert report.novel
