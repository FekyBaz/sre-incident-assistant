"""A provider-neutral view of "what changed recently".

Correlation needs one shape of commit, whether it came from the GitHub API or
from a local checkout.  The local provider matters at 03:00: it needs no token,
no network and no rate limit, and it can see the full patch.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from datetime import datetime

from app.tools.log_signatures import parse_timestamp

_FIELD_SEP = "\x1f"
_RECORD_SEP = "\x1e"


class ChangesError(RuntimeError):
    """Raised when change history cannot be read."""


@dataclass(frozen=True)
class ChangeCommit:
    sha: str
    message: str
    committed_at: datetime | None
    author: str | None = None
    files: tuple[str, ...] = ()
    patch: str = ""
    url: str | None = None


@dataclass
class LocalGitProvider:
    """Read recent commits and patches from a checkout on disk."""

    path: str
    timeout: float = 20.0
    _env: dict[str, str] = field(default_factory=dict)

    def _run(self, args: list[str]) -> str:
        try:
            completed = subprocess.run(
                ["git", "-C", self.path, *args],
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise ChangesError("git is not installed.") from exc
        except subprocess.TimeoutExpired as exc:
            raise ChangesError(f"git {' '.join(args)} timed out.") from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip().splitlines()
            raise ChangesError(detail[0] if detail else f"git {' '.join(args)} failed.")
        return completed.stdout

    def recent_commits(self, limit: int = 10) -> list[ChangeCommit]:
        limit = max(1, min(limit, 100))
        out = self._run(
            [
                "log",
                f"-n{limit}",
                "--date=iso-strict",
                f"--pretty=format:{_RECORD_SEP}%H{_FIELD_SEP}%aI{_FIELD_SEP}%an{_FIELD_SEP}%s",
                "--name-only",
            ]
        )
        commits: list[ChangeCommit] = []
        for block in out.split(_RECORD_SEP):
            block = block.strip("\n")
            if not block.strip():
                continue
            header, _, files_blob = block.partition("\n")
            parts = header.split(_FIELD_SEP)
            if len(parts) < 4:
                continue
            sha, committed, author, subject = parts[0], parts[1], parts[2], parts[3]
            files = tuple(line.strip() for line in files_blob.splitlines() if line.strip())
            commits.append(
                ChangeCommit(
                    sha=sha,
                    message=subject,
                    committed_at=parse_timestamp(committed),
                    author=author or None,
                    files=files,
                )
            )
        return commits

    def commit_patch(self, sha: str, max_chars: int = 60_000) -> str:
        out = self._run(
            ["show", "--format=", "--patch", "--unified=3", "--no-color", sha]
        )
        return out[:max_chars]


def commits_from_github(client, repository: str, limit: int = 10, diffs: int = 3) -> list[ChangeCommit]:
    """Adapt the GitHub client to :class:`ChangeCommit`.

    ``get_recent_commits`` makes one extra request per commit to learn its files.
    That is the repo's own N+1 problem, so the number of file lookups is capped.
    """
    commits: list[ChangeCommit] = []
    for index, commit in enumerate(client.get_recent_commits(repository, limit=limit)):
        patch = ""
        if index < diffs:
            try:
                patch = client.get_commit_diff(repository, commit.sha).patch
            except Exception:  # noqa: BLE001 - a missing patch must not kill the run
                patch = ""
        commits.append(
            ChangeCommit(
                sha=commit.sha,
                message=commit.message,
                committed_at=parse_timestamp(commit.committed_at),
                author=commit.author,
                files=tuple(commit.files),
                patch=patch,
                url=commit.url,
            )
        )
    return commits
