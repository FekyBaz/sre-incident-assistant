"""Run the deterministic investigation from any entry point.

The CLI and the Streamlit app both need the same three steps: read the change
history, correlate it with the log, and investigate without a model. Keeping
that in one place means the UI cannot drift from the CLI, and it gives the
deterministic path a testable seam that does not import Streamlit.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from app.models.investigation import InvestigationRequest, InvestigationResult
from app.services.card import render_incident_card
from app.services.correlation import Correlation, correlate
from app.services.deterministic import DeterministicInvestigator
from app.tools.changes import ChangeCommit, LocalGitProvider, commits_from_github
from app.tools.github_client import get_github_client


@dataclass
class DeterministicRun:
    """The structured result and the correlation behind it."""

    result: InvestigationResult
    correlation: Correlation

    @property
    def card(self) -> str:
        """The card a responder reads, rendered from the computed findings."""
        return render_incident_card(self.result, self.correlation)

    def findings(self) -> list[tuple[str, str]]:
        return list(self.correlation.findings())


def run_deterministic(
    request: InvestigationRequest, commits: list[ChangeCommit]
) -> DeterministicRun:
    """Correlate the log against the commits and investigate, with no model."""
    correlation = correlate(request.log_content, commits)
    result = DeterministicInvestigator().investigate(
        request, commits, correlation=correlation
    )
    return DeterministicRun(result=result, correlation=correlation)


def commits_from_local(path: str, limit: int = 10) -> list[ChangeCommit]:
    """Read recent commits and their patches from a local checkout."""
    provider = LocalGitProvider(path)
    commits = provider.recent_commits(limit=limit)
    return [
        commit
        if commit.patch
        else replace(commit, patch=provider.commit_patch(commit.sha))
        for commit in commits
    ]


def commits_from_remote(repository: str, limit: int = 10) -> list[ChangeCommit]:
    """Read recent commits from a GitHub repository."""
    return commits_from_github(get_github_client(), repository, limit=limit)
