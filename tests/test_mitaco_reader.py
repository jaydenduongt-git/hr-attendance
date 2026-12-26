"""Unit tests for Week 2 1-way MITACOSQL -> PostgreSQL 18 punch reader."""

from __future__ import annotations

import datetime
import sys
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ingest.mitaco.reader import (  # noqa: E402
    WatermarkStore,
    build_mita_select_sql,
    canonical_punch_hash,
    to_vn_datetime,
    transform_rows,
)

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class MitacoReaderTests(unittest.TestCase):
    def test_select_sql_is_strictly_read_only_and_non_pii(self) -> None:
        sql = build_mita_select_sql().upper()
        self.assertIn("FROM DBO.CHECKINOUT", sql)
        for forbidden in ("INSERT", "UPDATE", "DELETE", "DROP", "TRUNCATE", "NHANVIEN", "HINHANH", "CMND", "TIENLUONG"):
            self.assertNotIn(forbidden, sql)

    def test_canonical_hash_is_deterministic_and_sensitive_to_fields(self) -> None:
        dt = datetime.datetime(2026, 12, 20, 8, 55, 58, tzinfo=VN_TZ)
        h1 = canonical_punch_hash(1001, "9001", dt, "CN1_MAY1")
        h2 = canonical_punch_hash(1001, " 9001 ", dt, " CN1_MAY1 ")
        h3 = canonical_punch_hash(1002, "9001", dt, "CN1_MAY1")
        self.assertEqual(h1, h2)
        self.assertNotEqual(h1, h3)
        self.assertEqual(len(h1), 64)

    def test_transform_rows_converts_naive_local_to_vn_tz(self) -> None:
        rows = [
            {
                "sourceRowId": 42,
                "deviceEmployeeCode": "123",
                "punchDateRaw": datetime.datetime(2026, 12, 20, 7, 30, 0),
                "deviceName": " CN2 ",
                "deviceNumber": 2,
                "punchType": "I",
            }
        ]
        out = transform_rows(rows)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["punchDate"].utcoffset(), datetime.timedelta(hours=7))
        self.assertEqual(out[0]["deviceName"], "CN2")
        self.assertEqual(out[0]["punchSource"], "MITA")

    def test_watermark_store_persists_in_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = WatermarkStore(Path(td) / "wm.db")
            self.assertIsNone(store.get("mitaco-lan-reader"))
            ts = to_vn_datetime(datetime.datetime(2026, 12, 25, 17, 0, 0))
            store.set("mitaco-lan-reader", ts)
            self.assertEqual(store.get("mitaco-lan-reader"), ts)


if __name__ == "__main__":
    unittest.main()
