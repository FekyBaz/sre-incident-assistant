import json
import shutil

import pytest

from app.cli import main
from demo.run_n_plus_one import build_repository

LOG = "demo/n_plus_one_regression/incident.log"


@pytest.fixture()
def repo():
    path = build_repository()
    try:
        yield str(path)
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_card_is_printed_for_a_local_checkout(repo, capsys):
    assert main(["--log", LOG, "--git-path", repo, "--limit", "5"]) == 0
    out = capsys.readouterr().out
    assert "INCIDENT CARD" in out
    assert "db_call_in_loop" in out
    assert "NEXT FIVE MINUTES" in out


def test_json_output_is_machine_readable(repo, capsys):
    assert main(["--log", LOG, "--git-path", repo, "--format", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["result"]["mode"] == "deterministic"
    assert payload["findings"][0]["id"] == "finding-onset"
    assert payload["card"].startswith("INCIDENT CARD")


def test_markdown_report_includes_timeline_and_suspects(repo, capsys):
    assert main(["--log", LOG, "--git-path", repo, "--format", "markdown"]) == 0
    out = capsys.readouterr().out
    assert "## Timeline" in out
    assert "## Suspect Changes" in out


def test_patterns_only_mode_needs_no_change_history(capsys):
    assert main(["--log", LOG, "--patterns"]) == 0
    out = capsys.readouterr().out
    assert "distinct patterns" in out


def test_missing_log_is_a_clean_error(capsys):
    assert main(["--log", "does-not-exist.log"]) == 2
    assert "cannot read log" in capsys.readouterr().err


def test_bad_git_path_is_a_clean_error(tmp_path, capsys):
    assert main(["--log", LOG, "--git-path", str(tmp_path / "nope")]) == 2
    assert "cannot read change history" in capsys.readouterr().err


def test_narration_without_a_model_key_warns_instead_of_failing(repo, capsys):
    assert main(["--log", LOG, "--git-path", repo, "--narrate"]) == 0
    captured = capsys.readouterr()
    assert "INCIDENT CARD" in captured.out
    assert "narration" in captured.err.lower()


def test_log_file_is_read_as_utf8(tmp_path, capsys):
    log = tmp_path / "arabic.log"
    log.write_text("2026-10-04T10:00:00Z INFO بدء التشغيل\n2026-10-04T10:05:00Z ERROR فشل الاتصال\n", encoding="utf-8")
    assert main(["--log", str(log)]) == 0
    assert "INCIDENT CARD" in capsys.readouterr().out


def test_demo_script_runs_without_network(capsys):
    from demo.run_n_plus_one import main as demo_main

    assert demo_main() == 0
    assert "INCIDENT CARD" in capsys.readouterr().out
