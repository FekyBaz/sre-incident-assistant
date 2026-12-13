"""Command line entry point.

At 03:00 nobody opens a dashboard.  This runs from the terminal next to the
service, with no API key, no GitHub token and no network:

    python -m app.cli --log /var/log/api.log --git-path /srv/app

Add ``--repo owner/name`` to read change history from GitHub instead, and
``--narrate`` to have a model explain the findings it is not allowed to invent.
"""

from __future__ import annotations

import argparse
import json
import sys

from app.models.investigation import InvestigationRequest
from app.services.card import render_incident_card
from app.services.correlation import correlate
from app.services.deterministic import DeterministicInvestigator
from app.services.narrator import NarrationRejected, narrate
from app.services.report import render_incident_report
from app.tools.changes import ChangesError, LocalGitProvider, commits_from_github
from app.tools.github_client import GitHubClientError, get_github_client
from app.tools.log_signatures import analyze_signatures


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sre-incident-assistant",
        description="Correlate a log against recent changes and print an incident card.",
    )
    parser.add_argument("--log", required=True, help="Path to the incident log file.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--git-path", help="Path to a local git checkout.")
    source.add_argument("--repo", help="GitHub repository as owner/name or a URL.")
    parser.add_argument("--limit", type=int, default=10, help="How many recent commits to read.")
    parser.add_argument(
        "--format",
        choices=["card", "markdown", "json"],
        default="card",
        help="Output format (default: card).",
    )
    parser.add_argument("--title", default="Incident", help="Incident title for the report.")
    parser.add_argument(
        "--description",
        default="Investigated from the supplied log and change history.",
        help="Incident description for the report.",
    )
    parser.add_argument(
        "--severity",
        choices=["low", "medium", "high", "critical"],
        default="high",
        help="Incident severity for the report.",
    )
    parser.add_argument(
        "--narrate",
        action="store_true",
        help="Ask the configured model to explain the computed findings.",
    )
    parser.add_argument(
        "--patterns",
        action="store_true",
        help="Print only the log pattern summary and exit.",
    )
    return parser


def _read_log(path: str) -> str:
    with open(path, "rb") as handle:
        return handle.read().decode("utf-8", errors="replace")


def _load_commits(args: argparse.Namespace):
    if args.git_path:
        return LocalGitProvider(args.git_path).recent_commits(limit=args.limit), _patch_loader(
            args.git_path
        )
    if args.repo:
        return commits_from_github(get_github_client(), args.repo, limit=args.limit), None
    return [], None


def _patch_loader(git_path: str):
    provider = LocalGitProvider(git_path)

    def load(sha: str) -> str:
        return provider.commit_patch(sha)

    return load


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        content = _read_log(args.log)
    except OSError as exc:
        print(f"error: cannot read log: {exc}", file=sys.stderr)
        return 2

    if args.patterns:
        report = analyze_signatures(content)
        print(report.noise_line)
        for signature in report.top(10):
            print(signature.one_line())
        return 0

    try:
        commits, patch_loader = _load_commits(args)
    except (ChangesError, GitHubClientError) as exc:
        print(f"error: cannot read change history: {exc}", file=sys.stderr)
        return 2

    if patch_loader is not None:
        commits = [
            commit
            if commit.patch
            else type(commit)(
                sha=commit.sha,
                message=commit.message,
                committed_at=commit.committed_at,
                author=commit.author,
                files=commit.files,
                patch=patch_loader(commit.sha),
                url=commit.url,
            )
            for commit in commits
        ]

    request = InvestigationRequest(
        incident={
            "title": args.title,
            "description": args.description,
            "severity": args.severity,
            "github_repository": args.repo,
        },
        log_content=content,
    )

    correlation = correlate(content, commits)
    result = DeterministicInvestigator().investigate(request, commits, correlation=correlation)

    narration = None
    if args.narrate:
        try:
            narration = narrate(correlation, get_llm_service())
            result.mode = "narrated"
        except NarrationRejected as exc:
            print(f"warning: model narration rejected: {exc}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 - narration is optional
            print(f"warning: model narration unavailable: {exc}", file=sys.stderr)

    if args.format == "json":
        payload = {
            "result": result.model_dump(),
            "card": render_incident_card(result, correlation, narration),
            "findings": [
                {"id": finding_id, "text": text} for finding_id, text in correlation.findings()
            ],
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    elif args.format == "markdown":
        print(render_incident_report(result))
    else:
        print(render_incident_card(result, correlation, narration))
    return 0


def get_llm_service():
    from app.services.llm import get_llm_service as factory

    return factory()


if __name__ == "__main__":
    raise SystemExit(main())
