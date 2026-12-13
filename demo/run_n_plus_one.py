"""Reproduce the N+1 scenario end to end with no network, no token, no model.

    python demo/run_n_plus_one.py

Builds a throwaway git repository whose history matches the incident log, then
runs the correlation CLI against it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from app.cli import main as cli_main

DEMO = Path(__file__).resolve().parent
BEFORE = '''"""Orders endpoint, before the regression."""

def get_orders_with_items(db, order_ids):
    orders = db.fetch_orders(order_ids)
    items_by_order = db.fetch_items_for_orders(order_ids)
    for order in orders:
        order["items"] = items_by_order.get(order["id"], [])
    return orders
'''

REGRESSED = (DEMO / "n_plus_one_regression" / "app.py").read_text()


def _git(repo: Path, *args: str, when: str | None = None) -> None:
    env = dict(os.environ)
    if when:
        env["GIT_AUTHOR_DATE"] = when
        env["GIT_COMMITTER_DATE"] = when
    env.setdefault("GIT_AUTHOR_NAME", "demo")
    env.setdefault("GIT_AUTHOR_EMAIL", "demo@example.com")
    env.setdefault("GIT_COMMITTER_NAME", "demo")
    env.setdefault("GIT_COMMITTER_EMAIL", "demo@example.com")
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )


def build_repository() -> Path:
    repo = Path(tempfile.mkdtemp(prefix="sre-demo-"))
    _git(repo, "init", "-q")
    (repo / "app.py").write_text(BEFORE)
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-qm", "orders: batch fetch items for the order list",
         when="2026-10-04T09:52:00+00:00")
    (repo / "app.py").write_text(REGRESSED)
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-qm", "orders: load items per order",
         when="2026-10-04T09:58:30+00:00")
    return repo


def main() -> int:
    repo = build_repository()
    try:
        return cli_main(
            [
                "--log",
                str(DEMO / "n_plus_one_regression" / "incident.log"),
                "--git-path",
                str(repo),
                "--limit",
                "5",
                "--title",
                "API latency regression after deployment",
                "--severity",
                "high",
            ]
        )
    finally:
        shutil.rmtree(repo, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
