"""Log signature extraction and onset detection.

The plain :class:`~app.tools.log_analyzer.LogAnalyzer` answers "what levels are in
this file".  At 03:00 that is not the question.  The questions are:

* which message patterns are new, and when did they start;
* which minute did the incident actually begin;
* how much of the file can be thrown away before a human reads it.

This module answers those, deterministically, with no model and no network.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

_ISO = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
)
_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_HEX = re.compile(r"\b0x[0-9a-fA-F]+\b")
_IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")
_NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])")
_LEVEL = re.compile(
    r"\b(?P<level>TRACE|DEBUG|INFO|WARN|WARNING|ERROR|FATAL|CRITICAL)\b", re.IGNORECASE
)

ERROR_LEVELS = frozenset({"ERROR", "FATAL", "CRITICAL"})
WARN_LEVELS = frozenset({"WARN", "WARNING"})

DEFAULT_MAX_LINES = 200_000
_HEAD_LINES = 500
_MAX_SIGNATURES = 60
_SUSTAIN_WINDOW = timedelta(minutes=10)


@dataclass(frozen=True)
class LogRecord:
    ts: datetime | None
    level: str | None
    template: str
    raw: str

    @property
    def is_error(self) -> bool:
        return self.level in ERROR_LEVELS


@dataclass(frozen=True)
class Signature:
    template: str
    count: int
    baseline_count: int
    incident_count: int
    first_seen: datetime | None
    last_seen: datetime | None
    levels: tuple[str, ...]
    sample: str
    rate_ratio: float | None = None

    @property
    def is_new(self) -> bool:
        return self.baseline_count == 0 and self.incident_count > 0

    @property
    def is_spiking(self) -> bool:
        return self.rate_ratio is not None and self.rate_ratio >= 3.0 and self.incident_count >= 3

    def one_line(self) -> str:
        flag = "NEW" if self.is_new else ("SPIKE" if self.is_spiking else "")
        head = f"{self.count:>5}x"
        return f"{head} {flag:<5} {self.template}"[:220]


@dataclass
class SignatureReport:
    total_lines: int
    parsed_records: int
    timed_records: int
    untimed_records: int
    window_start: datetime | None
    window_end: datetime | None
    signatures: list[Signature] = field(default_factory=list)
    novel: list[Signature] = field(default_factory=list)
    spiking: list[Signature] = field(default_factory=list)
    onset: datetime | None = None
    onset_basis: str = "no timestamps in log"
    has_baseline: bool = False
    error_minutes: list[tuple[datetime, int]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def distinct_signatures(self) -> int:
        return len(self.signatures)

    @property
    def noise_ratio(self) -> float:
        """Share of lines that are repeats of an already-seen pattern."""
        if not self.parsed_records:
            return 0.0
        return 1.0 - (self.distinct_signatures / self.parsed_records)

    def top(self, limit: int = 5) -> list[Signature]:
        """Signatures worth a human's attention, worst first.

        New patterns beat repeat patterns, then volume inside the incident window.
        """
        ranked = sorted(
            self.signatures,
            key=lambda s: (s.is_new, s.is_spiking, s.incident_count, s.count),
            reverse=True,
        )
        return ranked[:limit]

    @property
    def noise_line(self) -> str:
        if not self.parsed_records:
            return "no log lines parsed"
        new = len(self.novel)
        return (
            f"{self.parsed_records:,} lines -> {self.distinct_signatures} distinct patterns; "
            f"{new} of them first appear at onset"
        )


def parse_timestamp(value: object) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    match = re.match(r"^(.*[+-]\d{2})(\d{2})$", text)
    if match:
        text = f"{match.group(1)}:{match.group(2)}"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def template_for(raw: str) -> str:
    """Collapse a log line to its stable shape.

    Timestamps, ids, addresses and numbers are what differ between two
    occurrences of the same event, so they become placeholders.
    """
    text = _ISO.sub("<ts>", raw)
    text = _UUID.sub("<id>", text)
    text = _HEX.sub("<hex>", text)
    text = _IP.sub("<ip>", text)
    text = _NUM.sub("<n>", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:300]


def _level_of(raw: str) -> str | None:
    match = _LEVEL.search(raw)
    return match.group("level").upper() if match else None


def _records_from_json(text: str, warnings: list[str]) -> list[LogRecord]:
    payloads: list[object] = []
    try:
        decoded = json.loads(text)
        payloads = decoded if isinstance(decoded, list) else [decoded]
    except json.JSONDecodeError:
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                payloads.append(json.loads(line))
            except json.JSONDecodeError:
                warnings.append("Some JSON lines could not be parsed.")

    records: list[LogRecord] = []
    for payload in payloads:
        if not isinstance(payload, dict):
            raw = str(payload)
            records.append(LogRecord(parse_timestamp(None), _level_of(raw), template_for(raw), raw[:4000]))
            continue
        ts = next(
            (
                payload.get(key)
                for key in ("timestamp", "time", "datetime", "@timestamp", "ts")
                if payload.get(key)
            ),
            None,
        )
        level = next(
            (payload.get(key) for key in ("level", "severity", "log_level") if payload.get(key)),
            None,
        )
        message = next(
            (
                payload.get(key)
                for key in ("message", "msg", "error", "exception", "event")
                if payload.get(key)
            ),
            None,
        )
        raw = json.dumps(payload, ensure_ascii=False, default=str)
        body = str(message) if message is not None else raw
        records.append(
            LogRecord(
                ts=parse_timestamp(ts),
                level=(str(level).upper()[:30] if level else _level_of(raw)),
                template=template_for(body),
                raw=raw[:4000],
            )
        )
    return records


def parse_records(
    content: str, max_lines: int = DEFAULT_MAX_LINES
) -> tuple[list[LogRecord], list[str], int]:
    """Parse every line, keeping the tail when a file is too large.

    The old analyzer kept the *first* 2000 lines and dropped the rest, which is
    exactly backwards: incidents live at the end of the file.
    """
    warnings: list[str] = []
    text = content.replace("\x00", "").strip()
    if not text:
        return [], ["Log input is empty."], 0

    if text.startswith(("{", "[")):
        records = _records_from_json(text, warnings)
        total = len(records)
        if total > max_lines:
            warnings.append(
                f"Input contained {total:,} JSON records; kept the first {_HEAD_LINES} "
                f"and the last {max_lines - _HEAD_LINES:,}."
            )
            records = records[:_HEAD_LINES] + records[-(max_lines - _HEAD_LINES) :]
        return records, warnings, total

    lines = [line for line in text.splitlines() if line.strip()]
    total = len(lines)
    if total > max_lines:
        warnings.append(
            f"Input contained {total:,} lines; kept the first {_HEAD_LINES} "
            f"and the last {max_lines - _HEAD_LINES:,}."
        )
        lines = lines[:_HEAD_LINES] + lines[-(max_lines - _HEAD_LINES) :]

    records = []
    for line in lines:
        ts_match = _ISO.search(line)
        records.append(
            LogRecord(
                ts=parse_timestamp(ts_match.group(0)) if ts_match else None,
                level=_level_of(line),
                template=template_for(line),
                raw=line[:4000],
            )
        )
    return records, warnings, total


def _minute(ts: datetime) -> datetime:
    return ts.replace(second=0, microsecond=0)


def detect_onset(records: list[LogRecord]) -> tuple[datetime | None, str, bool]:
    """Return the minute the incident began, how that was decided, and whether
    there is a quiet baseline before it.

    Deterministic rule: the first minute containing an error-level line.  It is
    marked "sustained" when further error minutes follow inside ten minutes,
    because a single stray error is usually not an incident.
    """
    error_minutes = sorted({_minute(r.ts) for r in records if r.ts and r.is_error})
    if not error_minutes:
        warn_minutes = sorted(
            {_minute(r.ts) for r in records if r.ts and r.level in WARN_LEVELS}
        )
        if warn_minutes:
            first = warn_minutes[0]
            return first, "first warning minute, no error lines in the log", _has_baseline(records, first)
        return None, "no error or warning lines with timestamps", False

    first = error_minutes[0]
    sustained = any(first < minute <= first + _SUSTAIN_WINDOW for minute in error_minutes[1:])
    basis = "first error minute, sustained" if sustained else "first error minute"
    return first, basis, _has_baseline(records, first)


def _has_baseline(records: list[LogRecord], onset: datetime) -> bool:
    return any(r.ts and _minute(r.ts) < onset for r in records)


def analyze_signatures(
    content: str,
    max_lines: int = DEFAULT_MAX_LINES,
) -> SignatureReport:
    records, warnings, total_lines = parse_records(content, max_lines=max_lines)
    timed = [r for r in records if r.ts]
    onset, onset_basis, has_baseline = detect_onset(records)

    window_start = min((r.ts for r in timed), default=None)
    window_end = max((r.ts for r in timed), default=None)

    baseline_minutes = 1.0
    incident_minutes = 1.0
    if onset and window_start and window_end:
        baseline_minutes = max(1.0, (onset - window_start).total_seconds() / 60)
        incident_minutes = max(1.0, (window_end - onset).total_seconds() / 60)

    grouped: dict[str, list[LogRecord]] = defaultdict(list)
    for record in records:
        grouped[record.template].append(record)

    signatures: list[Signature] = []
    for template, items in grouped.items():
        in_incident = [r for r in items if r.ts and onset and r.ts >= onset]
        in_baseline = [r for r in items if r.ts and (not onset or r.ts < onset)]
        stamps = [r.ts for r in items if r.ts]
        # Rate ratios use per-minute counts so a long baseline cannot hide a spike.
        ratio = None
        if in_baseline:
            ratio = (len(in_incident) / incident_minutes) / (
                len(in_baseline) / baseline_minutes
            )
        signatures.append(
            Signature(
                template=template,
                count=len(items),
                baseline_count=len(in_baseline),
                incident_count=len(in_incident),
                first_seen=min(stamps) if stamps else None,
                last_seen=max(stamps) if stamps else None,
                levels=tuple(sorted({r.level for r in items if r.level})),
                sample=max(items, key=lambda r: len(r.raw)).raw,
                rate_ratio=ratio,
            )
        )

    signatures.sort(key=lambda s: (s.incident_count, s.count), reverse=True)

    novel = [s for s in signatures if s.is_new and s.incident_count > 0]
    spiking = [s for s in signatures if s.is_spiking and not s.is_new]
    spiking.sort(key=lambda s: s.incident_count, reverse=True)

    error_counts: Counter[datetime] = Counter(
        _minute(r.ts) for r in records if r.ts and r.is_error
    )

    return SignatureReport(
        total_lines=total_lines,
        parsed_records=len(records),
        timed_records=len(timed),
        untimed_records=len(records) - len(timed),
        window_start=window_start,
        window_end=window_end,
        signatures=signatures[:_MAX_SIGNATURES],
        novel=novel,
        spiking=spiking,
        onset=onset,
        onset_basis=onset_basis,
        has_baseline=has_baseline,
        error_minutes=sorted(error_counts.items()),
        warnings=warnings,
    )
