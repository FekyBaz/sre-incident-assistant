from app.tools.log_signatures import analyze_signatures, detect_onset, parse_records, template_for


def test_timestamps_and_numbers_become_placeholders():
    template = template_for(
        "2026-10-04T10:05:48Z ERROR database timeout route=/orders pool_wait_ms=3100 id=7f3a"
    )
    assert template.startswith("<ts> ERROR database timeout")
    assert "3100" not in template
    assert "route=/orders" in template


def test_events_differing_only_in_values_cluster_together():
    content = "\n".join(
        f"2026-10-04T10:0{i}:00Z ERROR database timeout route=/orders pool_wait_ms={1000 + i}"
        for i in range(5)
    )
    report = analyze_signatures(content)
    assert report.distinct_signatures == 1
    assert report.signatures[0].count == 5


def test_tail_of_a_large_log_is_kept():
    """Regression: the old analyzer read the first 2000 lines and missed the
    incident, which is always at the end of the file."""
    lines = [f"2026-10-04T09:{i // 60:02d}:{i % 60:02d}Z INFO heartbeat ok" for i in range(4000)]
    lines += [
        f"2026-10-04T10:{i // 60:02d}:{i % 60:02d}Z ERROR database pool exhausted"
        for i in range(60)
    ]
    report = analyze_signatures("\n".join(lines), max_lines=2000)

    assert report.total_lines == 4060
    assert report.onset is not None
    assert report.onset.strftime("%H:%M") == "10:00"
    assert report.novel, "the error pattern that appears at the end must be found"
    assert "database pool exhausted" in report.novel[0].template
    assert report.warnings


def test_onset_is_the_first_error_minute_and_reports_a_baseline():
    content = "\n".join(
        [
            "2026-10-04T09:58:00Z INFO request route=/orders duration_ms=188",
            "2026-10-04T09:59:00Z INFO request route=/orders duration_ms=191",
            "2026-10-04T10:05:48Z ERROR request latency regression",
            "2026-10-04T10:05:49Z ERROR database timeout",
        ]
    )
    report = analyze_signatures(content)
    assert report.onset.strftime("%H:%M") == "10:05"
    assert report.has_baseline
    assert "first error minute" in report.onset_basis


def test_warning_only_log_still_yields_an_onset():
    content = "\n".join(
        [
            "2026-10-04T10:00:00Z INFO deployment completed version=1",
            "2026-10-04T10:05:47Z WARN database query count elevated queries=51",
        ]
    )
    report = analyze_signatures(content)
    assert report.onset is not None
    assert "warning" in report.onset_basis


def test_untimed_log_has_no_onset():
    report = analyze_signatures("ERROR database timeout\nWARN retrying")
    assert report.onset is None
    assert report.untimed_records == 2
    assert "no error or warning" in report.onset_basis


def test_json_records_are_parsed_with_timestamps():
    content = (
        '{"timestamp":"2026-10-04T10:00:00Z","level":"INFO","message":"started"}\n'
        '{"timestamp":"2026-10-04T10:05:00Z","level":"ERROR","message":"connection refused"}\n'
    )
    records, _, total = parse_records(content)
    assert total == 2
    assert records[1].level == "ERROR"
    assert records[1].ts is not None


def test_noise_line_describes_the_reduction():
    content = "\n".join(
        f"2026-10-04T10:0{i % 6}:00Z INFO heartbeat ok" for i in range(50)
    )
    report = analyze_signatures(content)
    assert "50 lines" in report.noise_line
    assert report.noise_ratio > 0.9


def test_detect_onset_marks_sustained_errors():
    content = "\n".join(
        [
            "2026-10-04T10:00:00Z INFO ok",
            "2026-10-04T10:05:00Z ERROR boom",
            "2026-10-04T10:06:00Z ERROR boom",
        ]
    )
    records, _, _ = parse_records(content)
    onset, basis, has_baseline = detect_onset(records)
    assert onset.strftime("%H:%M") == "10:05"
    assert "sustained" in basis
    assert has_baseline
