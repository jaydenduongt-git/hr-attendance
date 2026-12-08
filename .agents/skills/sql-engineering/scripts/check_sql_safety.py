#!/usr/bin/env python3
"""Deterministic, read-only SQL query safety and smell scanner."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

MUTATING_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE)\b",
    re.IGNORECASE,
)
SMELL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("SELECT * (prefer explicit columns)", re.compile(r"\bSELECT\s+\*", re.IGNORECASE)),
    ("SELECT DISTINCT (verify grain/join is not fanning out)", re.compile(r"\bSELECT\s+DISTINCT\b(?!\s+ON\b)", re.IGNORECASE)),
]


def _strip_comments(sql_text: str) -> str:
    no_block = re.sub(r"/\*.*?\*/", " ", sql_text, flags=re.DOTALL)
    return re.sub(r"--[^\n]*", " ", no_block)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify SQL files are read-only and check common readability/grain smells.")
    parser.add_argument("paths", nargs="+", type=Path, help="SQL query file(s)")
    parser.add_argument("--strict-smells", action="store_true", help="Exit non-zero if readability/grain smells are found")
    args = parser.parse_args()

    errors: list[str] = []
    warnings: list[str] = []
    checked = 0
    for p in args.paths:
        if not p.is_file():
            continue
        checked += 1
        cleaned = _strip_comments(p.read_text(encoding="utf-8"))
        for match in MUTATING_RE.finditer(cleaned):
            line_no = cleaned.count("\n", 0, match.start()) + 1
            errors.append(f"{p}:{line_no}: mutating keyword {match.group(1).upper()!r}")
        for label, pat in SMELL_PATTERNS:
            for match in pat.finditer(cleaned):
                line_no = cleaned.count("\n", 0, match.start()) + 1
                warnings.append(f"{p}:{line_no}: {label}")

    if checked == 0:
        print("No SQL files found.", file=sys.stderr)
        return 1
    for w in warnings:
        print(f"WARN: {w}")
    if errors:
        for err in errors:
            print(f"BLOCKED: {err}")
        return 1
    if args.strict_smells and warnings:
        return 1
    print(f"OK: {checked} SQL file(s) are read-only ({len(warnings)} smell warning(s)).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
