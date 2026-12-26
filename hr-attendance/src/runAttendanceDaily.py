#!/usr/bin/env python3
"""Flexible daily orchestrator for PMK HR Attendance (morning / evening / all)."""
from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
import logging
from pathlib import Path
import sys

log = logging.getLogger("hr_attendance.daily")
STATUS_FILE = Path(__file__).resolve().parents[1] / "logs" / "daily_status.json"


def _record_status(phase: str, status: str) -> None:
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()
    try:
        data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    day_entry = data.get(today, {})
    day_entry[phase] = status
    data[today] = day_entry
    STATUS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def compute_window(today: date | None = None, lookback_days: int = 7) -> tuple[str, str, str]:
    """Return (yesterday_str, window_start_str, yesterday_str) for daily runs."""
    ref = today or date.today()
    yesterday = ref - timedelta(days=1)
    window_start = yesterday - timedelta(days=max(lookback_days - 1, 0))
    y_str = yesterday.isoformat()
    return y_str, window_start.isoformat(), y_str


def run_phase(phase: str, *, lookback_days: int = 7, dry_run: bool = False) -> int:
    """Execute 'morning', 'evening', or 'all' attendance pipeline steps."""
    from src import extractScheduleFromPic, ingestReviewedToMssql, syncDailyReviewGsheet

    yesterday, window_start, window_end = compute_window(lookback_days=lookback_days)
    dry_flag = ["--dry-run"] if dry_run else []

    if phase in ("morning", "all"):
        log.info("=== MORNING PHASE: extractScheduleFromPic (auto-skips unchanged images) ===")
        rc = extractScheduleFromPic.main(dry_flag)
        if rc != 0:
            log.error("extractScheduleFromPic failed with exit code %d", rc)
            if not dry_run:
                _record_status("morning", "failed")
            return rc

        log.info("=== MORNING PHASE: syncDailyReviewGsheet (%s .. %s) ===", yesterday, yesterday)
        rc = syncDailyReviewGsheet.main(["0", yesterday, yesterday, *dry_flag])
        if not dry_run:
            _record_status("morning", "passed" if rc == 0 else "failed")
        if rc != 0:
            log.error("syncDailyReviewGsheet failed with exit code %d", rc)
            return rc

    if phase in ("evening", "all"):
        log.info("=== EVENING PHASE: ingestReviewedToMssql (%s .. %s) ===", window_start, window_end)
        rc = ingestReviewedToMssql.main(["0", window_start, window_end, *dry_flag])
        if rc == 2:
            log.warning("ingestReviewedToMssql completed with partial validation issues (see Sync Errors tab)")
            if not dry_run:
                _record_status("evening", "passed")
            return 0
        if not dry_run:
            _record_status("evening", "passed" if rc == 0 else "failed")
        if rc != 0:
            log.error("ingestReviewedToMssql failed with exit code %d", rc)
            return rc

    return 0


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run daily HR attendance pipeline")
    parser.add_argument("--phase", choices=("morning", "evening", "all"), default="all")
    parser.add_argument("--lookback-days", type=int, default=7, help="Days back from yesterday for evening sync")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    return run_phase(args.phase, lookback_days=args.lookback_days, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
