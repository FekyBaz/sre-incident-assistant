"""Deterministic code-shape signals in a commit diff.

A model can describe a diff; it cannot be trusted to notice the same thing twice.
These detectors look for a small set of shapes that account for a large share of
real production regressions, and they report the exact line they saw so a human
can check it in seconds.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_FILE_HEADER = re.compile(r"^--- (?P<name>.+?) ---$")
_DIFF_FILE = re.compile(r"^\+\+\+ b/(?P<name>.+)$")
_LOOP = re.compile(r"^(?P<indent>\s*)(?:for|while)\s+.+:\s*$")
_WHILE_TRUE = re.compile(r"^\s*while\s+True\s*:")
_DB_CALL = re.compile(
    r"(?:\bdb\b|\bdatabase\b|\bsession\b|\bcursor\b|\bconn(?:ection)?\b|"
    r"\.query\(|\.execute\(|\.fetch\w*\(|\.filter\(|\.objects\.|"
    r"requests\.|httpx\.|\.send\()"
)
_RESOURCE = re.compile(
    r"(pool_size|max_connections|pool_max|max_pool|max_workers|workers\s*=|replicas\s*=|"
    r"memory_limit|cpu_limit|concurrency|connection_limit|threads\s*=)",
    re.IGNORECASE,
)
_TIMEOUT = re.compile(r"timeout\s*=\s*([\w.]+)", re.IGNORECASE)
_DEBUG = re.compile(r"(debug\s*=\s*True|DEBUG\s*=\s*True|feature_flag\w*\s*=\s*True)")
_CONFIG_PATH = re.compile(
    r"(^|/)(\.env[\w.-]*|[\w.-]+\.(ya?ml|toml|ini|conf|cfg|properties|json)|settings\.py|"
    r"config\.py|values\.ya?ml)$",
    re.IGNORECASE,
)

_GROWTH_CONTAINER = re.compile(
    r"^(?P<indent>\s*)(?P<name>(?:self\.)?[A-Za-z_]\w*)\s*(?::[^=]+)?=\s*"
    r"(?:\{\}|\[\]|dict\(\)|list\(\)|set\(\)|defaultdict\([^)]*\))\s*$"
)
_GROWTH_WRITE = re.compile(
    r"^\s*(?P<name>(?:self\.)?[A-Za-z_]\w*)\s*"
    r"(?:\[[^\]]*\]\s*=|\\.append\(|\\.add\(|\\.setdefault\(|\\.update\()"
)
# Anything that bounds or evicts: an explicit size, an LRU wrapper, a removal, or
# a length guard. One of these in the change is enough to stop the detector.
_GROWTH_BOUND = re.compile(
    r"(maxsize\s*=|lru_cache|maxlen\s*=|\\.pop\(|\\.popitem\(|\\.popleft\(|\\.clear\(|"
    r"\\.discard\(|\\.remove\(|\bdel\s+|if\s+len\(|MAX_|_MAX\b|capacity)",
    re.IGNORECASE,
)

WEIGHTS = {
    "db_call_in_loop": 0.35,
    "unbounded_retry": 0.25,
    "timeout_weakened": 0.30,
    "resource_limit_change": 0.20,
    "config_file_changed": 0.15,
    "unbounded_growth": 0.25,
    "debug_flag_added": 0.15,
}


@dataclass(frozen=True)
class DiffSignal:
    kind: str
    file: str
    line: int | None
    detail: str
    snippet: str

    @property
    def weight(self) -> float:
        return WEIGHTS.get(self.kind, 0.1)

    def one_line(self) -> str:
        location = f"{self.file}:{self.line}" if self.line else self.file
        return f"{self.kind} at {location} - {self.detail}"


@dataclass(frozen=True)
class _Added:
    text: str
    line: int | None
    added: bool = True


def _file_from_line(line: str) -> str | None:
    header = _FILE_HEADER.match(line)
    if header:
        return header.group("name").strip()
    plus = _DIFF_FILE.match(line)
    if plus:
        return plus.group("name").strip()
    return None


def analyze_patch(patch: str) -> list[DiffSignal]:
    """Extract code-shape signals from a unified diff."""
    signals: list[DiffSignal] = []
    current_file = "unknown"
    added: list[_Added] = []
    removed: list[str] = []
    new_line: int | None = None

    def flush() -> None:
        if not added and not removed:
            return
        signals.extend(_detect(current_file, added, removed))

    for line in patch.splitlines():
        name = _file_from_line(line)
        if name:
            flush()
            current_file = name
            added, removed, new_line = [], [], None
            continue
        hunk = _HUNK.match(line)
        if hunk:
            new_line = int(hunk.group(1))
            continue
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            added.append(_Added(line[1:], new_line))
            if new_line is not None:
                new_line += 1
        elif line.startswith("-"):
            removed.append(line[1:])
        elif line.startswith(" "):
            # Context lines are unchanged, but they carry the structure the
            # added lines sit inside: a loop header is often unchanged.
            added.append(_Added(line[1:], new_line, added=False))
            if new_line is not None:
                new_line += 1
    flush()
    return signals


def _detect(file: str, added: list[_Added], removed: list[str]) -> list[DiffSignal]:
    signals: list[DiffSignal] = []
    if _CONFIG_PATH.search(file):
        signals.append(
            DiffSignal(
                kind="config_file_changed",
                file=file,
                line=None,
                detail="a configuration file changed in this commit",
                snippet="",
            )
        )

    # Database (or network) call inside a loop: the classic N+1.
    loop: _Added | None = None
    loop_indent = -1
    for item in added:
        text = item.text
        if not text.strip() or text.lstrip().startswith("#"):
            continue
        loop_match = _LOOP.match(text)
        if loop_match:
            loop = item
            loop_indent = len(loop_match.group("indent"))
            continue
        if loop is not None:
            indent = len(text) - len(text.lstrip())
            if indent <= loop_indent:
                loop = None
                loop_indent = -1
                continue
            if item.added and _DB_CALL.search(text):
                signals.append(
                    DiffSignal(
                        kind="db_call_in_loop",
                        file=file,
                        line=item.line,
                        detail=(
                            f"an I/O call sits inside the loop opened at line {loop.line}: "
                            "one round trip per iteration"
                        ),
                        snippet=text.strip()[:200],
                    )
                )
                loop = None
                loop_indent = -1

    added_only = [item for item in added if item.added]
    # A comment that mentions a sleep is not a sleep: only real code lines count,
    # otherwise a note like "# no sleep needed here" silently disables the check.
    added_code = [
        item for item in added_only if not item.text.lstrip().startswith("#")
    ]
    if any(_WHILE_TRUE.match(item.text) for item in added_code) and not any(
        "sleep" in item.text for item in added_code
    ):
        signals.append(
            DiffSignal(
                kind="unbounded_retry",
                file=file,
                line=None,
                detail="an unbounded retry loop was added with no sleep between attempts",
                snippet=next(i.text.strip() for i in added_code if _WHILE_TRUE.match(i.text))[:200],
            )
        )

    added_timeouts = {m.group(1) for i in added_only for m in _TIMEOUT.finditer(i.text)}
    removed_timeouts = {m.group(1) for text in removed for m in _TIMEOUT.finditer(text)}
    if removed_timeouts and not added_timeouts:
        signals.append(
            DiffSignal(
                kind="timeout_weakened",
                file=file,
                line=None,
                detail=(
                    "a timeout was removed or raised with nothing to replace it "
                    f"(was {', '.join(sorted(removed_timeouts))})"
                ),
                snippet=next((t for t in removed if "timeout" in t), "")[:200].strip(),
            )
        )
    elif added_timeouts & {"0", "None", "none"}:
        signals.append(
            DiffSignal(
                kind="timeout_weakened",
                file=file,
                line=None,
                detail="a timeout was set to zero or None",
                snippet=next((i.text for i in added_only if "timeout" in i.text), "")[:200].strip(),
            )
        )

    for item in added_only:
        if _RESOURCE.search(item.text):
            signals.append(
                DiffSignal(
                    kind="resource_limit_change",
                    file=file,
                    line=item.line,
                    detail="a pool, worker or resource limit changed",
                    snippet=item.text.strip()[:200],
                )
            )
            break

    # A collection that only ever grows. Only instance-level (`self.x`) and
    # module-level containers persist between calls, so a dict rebuilt inside a
    # function is not this shape and is not reported.
    containers = {}
    for item in added_only:
        match = _GROWTH_CONTAINER.match(item.text)
        if not match:
            continue
        if match.group("indent") and not match.group("name").startswith("self."):
            continue
        containers[match.group("name").split(".")[-1]] = item
    if containers and not any(_GROWTH_BOUND.search(item.text) for item in added_only):
        for item in added_only:
            write = _GROWTH_WRITE.match(item.text)
            if not write:
                continue
            container = containers.get(write.group("name").split(".")[-1])
            if container is None:
                continue
            signals.append(
                DiffSignal(
                    kind="unbounded_growth",
                    file=file,
                    line=item.line,
                    detail=(
                        "a collection that only grows was added: created at line "
                        f"{container.line} and written at line {item.line}, with nothing "
                        "that evicts, removes or bounds it"
                    ),
                    snippet=item.text.strip()[:200],
                )
            )
            break

    for item in added_only:
        if _DEBUG.search(item.text):
            signals.append(
                DiffSignal(
                    kind="debug_flag_added",
                    file=file,
                    line=item.line,
                    detail="a debug or feature flag was switched on",
                    snippet=item.text.strip()[:200],
                )
            )
            break

    return signals


def summarize(signals: list[DiffSignal], limit: int = 4) -> str:
    if not signals:
        return "no known regression shape detected in the changed code"
    seen: set[str] = set()
    parts: list[str] = []
    for signal in signals:
        if signal.kind in seen:
            continue
        seen.add(signal.kind)
        parts.append(signal.one_line())
        if len(parts) >= limit:
            break
    return "; ".join(parts)
