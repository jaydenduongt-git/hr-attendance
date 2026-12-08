#!/usr/bin/env python3
"""Deterministic, read-only SQL migration hygiene scanner."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

HAZARD_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Hardcoded prod/staging schema", re.compile(r'\b"?(prod|staging)"?\.', re.IGNORECASE)),
    ("Destructive DROP TABLE/SCHEMA", re.compile(r"\bDROP\s+(TABLE|SCHEMA)\b", re.IGNORECASE)),
    ("TRUNCATE statement", re.compile(r"\bTRUNCATE\b", re.IGNORECASE)),
    ("Unfiltered DELETE", re.compile(r"\bDELETE\s+FROM\b(?![^;]*\bWHERE\b)", re.IGNORECASE | re.DOTALL)),
]


def scan_file(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    findings: list[str] = []
    for label, pattern in HAZARD_PATTERNS:
        for match in pattern.finditer(text):
            line_no = text.count("\n", 0, match.start()) + 1
            findings.append(f"{path}:{line_no}: {label} -> {match.group(0).strip()!r}")
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Scan SQL migration files for common safety hazards.")
    parser.add_argument("paths", nargs="+", type=Path, help="SQL migration file(s) or directory")
    args = parser.parse_args()

    files: list[Path] = []
    for p in args.paths:
        if p.is_dir():
            files.extend(sorted(p.rglob("*.sql")))
        elif p.is_file():
            files.append(p)

    if not files:
        print("No SQL files found.", file=sys.stderr)
        return 1

    all_findings: list[str] = []
    for f in files:
        all_findings.extend(scan_file(f))

    if all_findings:
        for item in all_findings:
            print(f"HAZARD: {item}")
        return 1
    print(f"OK: scanned {len(files)} migration file(s) with 0 hazard findings.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
