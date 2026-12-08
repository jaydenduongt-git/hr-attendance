#!/usr/bin/env python3
"""Verify SQL queries only reference tables/columns declared in an allowlisted schema JSON."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

TABLE_REF_RE = re.compile(r"\b(?:FROM|JOIN)\s+([a-zA-Z_][a-zA-Z0-9_\.]*)(?:\s+(?:AS\s+)?([a-zA-Z_][a-zA-Z0-9_]*))?", re.I)
QUAL_COL_RE = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\.([a-zA-Z_][a-zA-Z0-9_]*)\b")


def check_sql_grounding(sql: str, schema: dict[str, list[str]]) -> list[str]:
    """Return grounding errors for any unknown table or alias.column reference."""
    errors: list[str] = []
    normalized = {t.lower(): {c.lower() for c in cols} for t, cols in schema.items()}
    aliases: dict[str, str] = {}
    for table, alias in TABLE_REF_RE.findall(sql):
        t_low = table.lower()
        if t_low not in normalized:
            errors.append(f"Unknown table referenced: {table}")
            continue
        aliases[t_low] = t_low
        aliases[t_low.split(".")[-1]] = t_low
        if alias and alias.lower() not in {"where", "on", "group", "order", "limit", "join", "left", "inner", "right"}:
            aliases[alias.lower()] = t_low
    for qualifier, col in QUAL_COL_RE.findall(sql):
        q_low = qualifier.lower()
        if q_low in aliases:
            target = aliases[q_low]
            if col.lower() not in normalized[target]:
                errors.append(f"Unknown column '{col}' on table '{target}'")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Check SQL against an allowlisted schema JSON.")
    parser.add_argument("--sql-file", type=Path, required=True)
    parser.add_argument("--schema-json", type=Path, required=True)
    args = parser.parse_args()
    schema = json.loads(args.schema_json.read_text(encoding="utf-8"))
    errors = check_sql_grounding(args.sql_file.read_text(encoding="utf-8"), schema)
    if errors:
        for err in errors:
            print(f"GROUNDING_ERROR: {err}", file=sys.stderr)
        return 1
    print("SQL grounding check passed: all referenced tables and qualified columns exist in schema.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
