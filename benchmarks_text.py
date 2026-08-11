"""The 22 Paper-2 benchmark problem statements, parsed from the source text file.

Nothing used to read `Paper2_BenchMark_Problems.txt`, so a benchmark run had to
be driven by pasting prose into a hard-coded constant, and
`benchmark_problem_id` was never set -- which meant the coverage gate in
`hydraulic_engine/benchmarks.py` never actually ran on a live design.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

SOURCE = Path(__file__).with_name("Paper2_BenchMark_Problems.txt")

# A problem starts at the left margin with "<n>." and runs to the next such line.
_START = re.compile(r"^\s*(\d{1,2})\.\s*(.*)$")
# The statements use curly quotes and em dashes; normalising them keeps the
# prompt text clean and avoids console-encoding artefacts in the trace.
_PUNCTUATION = str.maketrans({
    "“": '"', "”": '"', "‘": "'", "’": "'", "—": "-", "–": "-", "…": "...",
})


def _read(path: Path) -> str:
    for encoding in ("utf-8", "utf-8-sig", "cp1252", "latin-1"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


@lru_cache(maxsize=1)
def load(path: Path | None = None) -> dict[int, str]:
    """problem id -> the problem statement, whitespace-normalised."""
    text = _read(path or SOURCE).translate(_PUNCTUATION)
    problems: dict[int, list[str]] = {}
    current: int | None = None
    for line in text.splitlines():
        match = _START.match(line)
        if match and 1 <= int(match.group(1)) <= 99:
            current = int(match.group(1))
            problems[current] = [match.group(2)]
        elif current is not None:
            problems[current].append(line)
    out: dict[int, str] = {}
    for number, parts in problems.items():
        body = " ".join(" ".join(parts).split()).strip().strip('"').strip()
        if body:
            out[number] = body
    return out


def problem(number: int, path: Path | None = None) -> str:
    problems = load(path)
    if number not in problems:
        raise KeyError(f"benchmark problem {number} not found; available: {sorted(problems)}")
    return problems[number]


def ids(path: Path | None = None) -> list[int]:
    return sorted(load(path))


def title(number: int, path: Path | None = None) -> str:
    """A short label for the scoreboard, taken from the profile registry."""
    from hydraulic_engine.benchmarks import PROFILES

    profile = PROFILES.get(number)
    if profile:
        return str(profile.get("name") or f"problem {number}")
    words = problem(number, path).split()
    return " ".join(words[:8])


def parse_selection(text: str, path: Path | None = None) -> list[int]:
    """Turn `--benchmark` into a list: 'all', '6', '4,9,14', '1-5'."""
    available = ids(path)
    cleaned = (text or "").strip().lower()
    if cleaned in {"all", "*"}:
        return available
    selected: list[int] = []
    for chunk in cleaned.replace(" ", "").split(","):
        if not chunk:
            continue
        if "-" in chunk:
            low, _, high = chunk.partition("-")
            selected.extend(range(int(low), int(high) + 1))
        else:
            selected.append(int(chunk))
    unknown = [n for n in selected if n not in available]
    if unknown:
        raise ValueError(f"unknown benchmark problem(s) {unknown}; available: {available}")
    return list(dict.fromkeys(selected))


if __name__ == "__main__":  # pragma: no cover - developer aid
    problems = load()
    print(f"{len(problems)} benchmark problems in {SOURCE.name}\n")
    for number in sorted(problems):
        print(f"{number:2d}. [{title(number)}] {problems[number][:110]}...")
