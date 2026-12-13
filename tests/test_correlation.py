from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.services.correlation import correlate, extract_deploy_markers, extract_identifiers
from app.tools.changes import ChangeCommit
from app.tools.log_signatures import analyze_signatures

LOG = Path("demo/n_plus_one_regression/incident.log").read_text()
ONSET = datetime(2026, 10, 4, 10, 5, tzinfo=timezone.utc)

REGRESSION_PATCH = """--- app.py ---
@@ -1,6 +1,8 @@
 def get_orders_with_items(db, order_ids):
     orders = db.fetch_orders(order_ids)
     for order in orders:
-        order["items"] = []
+        order["items"] = db.fetch_items(order["id"])
     return orders
"""


def _commit(sha: str, minutes_before: float, files=("app.py",), patch=REGRESSION_PATCH, message="change"):
    return ChangeCommit(
        sha=sha,
        message=message,
        committed_at=ONSET - timedelta(minutes=minutes_before),
        files=tuple(files),
        patch=patch,
    )


def test_the_change_just_before_onset_ranks_first():
    recent = _commit("a" * 40, minutes_before=6)
    old = _commit("b" * 40, minutes_before=60 * 30, files=("README.md",), patch="", message="docs")
    after = _commit("c" * 40, minutes_before=-30, message="hotfix")

    correlation = correlate(LOG, [old, recent, after])

    assert correlation.onset == ONSET
    assert correlation.suspects[0].commit.sha == recent.sha
    assert correlation.suspects[0].score > correlation.suspects[1].score
    after_suspect = next(s for s in correlation.suspects if s.commit.sha == after.sha)
    assert after_suspect.minutes_before_onset < 0
    assert after_suspect.score < correlation.suspects[0].score


def test_verdict_names_the_change_and_the_gap_to_onset():
    correlation = correlate(LOG, [_commit("a" * 40, minutes_before=6)])
    assert "a" * 7 in correlation.verdict
    assert "before onset" in correlation.verdict
    assert "db_call_in_loop" in correlation.verdict


def test_deploy_marker_is_read_from_the_log():
    report = analyze_signatures(LOG)
    markers = extract_deploy_markers(report, LOG)
    assert len(markers) == 1
    assert markers[0].version == "2026.10.04"
    assert markers[0].at.strftime("%H:%M") == "10:00"


def test_identifiers_come_from_failing_lines():
    report = analyze_signatures(LOG)
    identifiers = extract_identifiers(report)
    assert "/orders" in identifiers


def test_confidence_is_bounded_and_reflects_evidence():
    strong = correlate(LOG, [_commit("a" * 40, minutes_before=6)])
    assert 0.7 <= strong.confidence <= 0.85

    empty = correlate(LOG, [])
    assert empty.confidence <= 0.3
    assert any("No change history" in item for item in empty.limitations)


def test_no_suspect_means_no_change_is_implicated():
    correlation = correlate(LOG, [_commit("a" * 40, minutes_before=-30, message="hotfix")])
    assert "does not support a change-caused incident" in correlation.verdict
    assert any("later than onset" in item for item in correlation.limitations)


def test_findings_have_stable_ids_for_the_narrator():
    correlation = correlate(LOG, [_commit("a" * 40, minutes_before=6)])
    ids = [finding_id for finding_id, _ in correlation.findings()]
    assert "finding-onset" in ids
    assert "finding-change-1" in ids
    assert any(finding_id.startswith("finding-signal-") for finding_id in ids)
    assert "finding-noise" in ids


def test_timeline_is_chronological():
    correlation = correlate(LOG, [_commit("a" * 40, minutes_before=6)])
    stamps = [item["at"] for item in correlation.timeline if item["at"]]
    assert stamps == sorted(stamps)
    kinds = {item["kind"] for item in correlation.timeline}
    assert {"change", "deploy", "onset"} <= kinds


def test_a_log_without_timestamps_still_produces_a_result():
    correlation = correlate("ERROR database timeout\nWARN retrying", [])
    assert correlation.onset is None
    assert "could not be established" in correlation.verdict
    assert correlation.confidence <= 0.3
