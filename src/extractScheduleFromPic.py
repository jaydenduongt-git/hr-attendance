#!/usr/bin/env python3
"""Weekly schedule picture -> SQL Server dbo.tbl_weeklyAttendancePicExtract."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sys
import time
import traceback
from typing import Optional
import unicodedata
import uuid

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
import gspread
import pandas as pd
from PIL import Image, ImageEnhance, ImageFilter
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.types import DATE, INT, NVARCHAR

if __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common import (
    SCHEMA_RE,
    RunLog,
    clean,
    create_mssql_engine,
    current_user,
    load_env,
    make_lookup_key,
    pg_url,
    remove_accents,
)

load_env(__file__)

log = logging.getLogger("pic_attendance")

TABLE = "tbl_weeklyAttendancePicExtract"
SCRIPT = Path(__file__).name
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
RETRYABLE = {429, 500, 502, 503, 504}

CSV_COLS = [
    "attendanceDate",
    "employeeNum",
    "employeeNickName",
    "week",
    "workPosition",
    "shiftAssigned",
    "branch",
    "extractedPicName",
    "executedBy",
    "workPeriod",
    "breakDuration",
]

WEEKDAYS = {"THỨ 2": 0, "THỨ 3": 1, "THỨ 4": 2, "THỨ 5": 3, "THỨ 6": 4, "THỨ 7": 5, "CHỦ NHẬT": 6}
BRANCH_PREFIX = {
    "CN BVB": "CN1",
    "CN TÂN UYÊN": "CN2",
    "CN TC4": "CN3",
    "CN DĨ AN": "CN4",
    "BVB": "CN1",
    "TC4": "CN2",
    "TU": "CN3",
    "DA": "CN4",
}
POSITION_BY_CODE = {
    "TLVH": "TLVH",
    "BP XLDH": "XLDH",
    "DP": "ĐIỀU PHỐI",
    "KH": "KHO HÀNG",
    "SH": "SOẠN HÀNG",
    "TX": "TÀI XẾ GN",
}

TITLE_RE = re.compile(r"(?:LỊCH\s+LÀM\s+VIỆC\s+(?P<branch>.*?)\s+)?TUẦN\s*(?P<week>\d{1,2})", re.I | re.S)
CODE_RE = re.compile(r"^CN\d+(?:_[A-Za-zĐđ0-9]+)+$")
HOURS_RE = re.compile(r"(\d{1,2})[:hH](\d{2})-(?:(\d{1,2})[:hH](\d{2}))?")

PROMPT = """
Bạn là bộ OCR bảng biểu chính xác tuyệt đối. Nhiệm vụ DUY NHẤT: CHÉP LẠI bảng "LỊCH LÀM VIỆC" trong ảnh thành JSON theo đúng schema.
Chỉ chép những gì NHÌN THẤY. Không suy luận, không sửa chính tả, không đoán, không bổ sung, không tóm tắt.

BỐ CỤC ẢNH
• Dòng tiêu đề trên cùng: "LỊCH LÀM VIỆC <chi nhánh> TUẦN <số>" (ví dụ "LỊCH LÀM VIỆC CN BVB TUẦN 44").
• Các cột bên trái (từ trái qua): VỊ TRÍ (nếu có), CA LÀM VIỆC, GIỜ LÀM VIỆC (THỜI GIAN), NGHỈ CA (thường chứa số phút ví dụ 30', 60'). Tiếp theo là 7 cột ngày; mỗi cột có ngày dạng dd/mm/yyyy và thứ ("THỨ 2"…"THỨ 7", "CHỦ NHẬT").
• Mỗi dòng ngang của bảng = một dòng dữ liệu. Nhiều dòng có thể có CÙNG mã ca và CÙNG giờ (ví dụ 6 dòng "CN1_SH_Ca1"):
  chúng là các dòng KHÁC NHAU, phải xuất đủ, đúng thứ tự từ trên xuống dưới. Dòng không có ai (toàn ô trống) vẫn phải xuất.

QUY TẮC CHÉP
1. title: chép nguyên văn dòng tiêu đề.
2. columns: đúng 7 phần tử, từ trái sang phải. date: chép NGUYÊN VĂN như in trong ảnh (dd/mm/yyyy), KHÔNG đổi định dạng,
   KHÔNG hoán đổi ngày/tháng. weekday: chép nguyên văn.
3. Giữ nguyên tuyệt đối dấu chấm (.) và dấu tiếng Việt trong tên nhân viên. SOI KỸ các dấu thanh nhỏ nằm phía trên/bên cạnh chữ in hoa có mũ hoặc móc (ví dụ: phân biệt rõ "C. TIẾN" có dấu sắc trên Ê với "C. TIÊN", "A ÂN" với "A AN", "A TUẤN" với "A TUÂN", "C. THÚY" với "C. THỦY").
4. rows:
   • row_no: 1, 2, 3… liên tục, không nhảy số.
   • position: nhãn cột VỊ TRÍ. Ô này thường được GỘP theo chiều dọc: lặp lại cùng nhãn cho MỌI dòng nằm trong khối gộp.
     Một nhãn (KHO HÀNG, SOẠN HÀNG, TÀI XẾ GN…) có thể xuất hiện ở nhiều khối tách rời; mỗi dòng lấy nhãn của khối chứa nó. Nếu ảnh không có cột Vị trí, hãy để trống "".
   • shift_code: chép đúng từng ký tự của cột CA LÀM VIỆC. MỖI DÒNG JSON CHỈ ĐƯỢC CHỨA DUY NHẤT 1 MÃ CA.
     Nếu ô trong ảnh có 2 mã ca gộp chung (ví dụ "CN2_KH_Ca1" và "CN2_KH_Ca2" viết xuống dòng),
     BẠN PHẢI TÁCH CHÚNG THÀNH 2 DÒNG ROW RIÊNG BIỆT. Tuyệt đối không viết dính liền.
     Giữ nguyên chữ hoa/thường. "Đ" là chữ Đ (D có gạch ngang), không phải "D".
   • work_hours: mỗi khung giờ in trong ô GIỜ LÀM VIỆC là MỘT phần tử (ô hai dòng "06:30-11:30" và "13:00-18:00" → 2 phần tử).
     Khung giờ để mở "04:00-....." → "04:00-". Chỉ chứa giờ, không kèm tên ca.
   • breakDuration: cột NGHỈ CA trong ảnh. Hãy chép lại phần số nguyên. Nếu ô ghi "30'" thì điền số 30, "60'" điền 60. Nếu ô trống hoặc không có cột này, điền null.
   • cells: ĐÚNG 7 phần tử theo thứ tự 7 cột ngày; weekday = nhãn thứ của chính cột đó.
5. names (trong mỗi ô):
   • Mỗi người/nickName là MỘT phần tử, chép chính xác như in.
   • Ô có nhiều tên (xuống dòng, HOẶC VIẾT DÍNH LỀN NHAU TRÊN CÙNG MỘT DÒNG như "A. PHONG A. AN") → BẠN PHẢI TỰ ĐỘNG TÁCH MỖI TÊN THÀNH MỘT PHẦN TỬ RIÊNG BIỆT.
   • Ô trống → names = []. Kể cả ô tô nền vàng mà không có chữ. TUYỆT ĐỐI KHÔNG dời mã từ ô khác sang để lấp chỗ trống.
   • Chữ khác ngoài mã/tên (ví dụ "14H-19H", "OFF", "NGHỈ", ghi chú) → đưa vào extra_text, KHÔNG đưa vào names.
6. Không bỏ sót dòng, không thêm dòng. Chỉ trả về JSON theo schema.
""".strip()


class Column(BaseModel):
    weekday: str = Field(description='Nhãn thứ của cột ("THỨ 2"…"THỨ 7", "CHỦ NHẬT")')
    date: str = Field(description="Ngày của cột, chép nguyên văn dd/mm/yyyy")


class Cell(BaseModel):
    weekday: str = Field(description="Nhãn thứ của CỘT chứa ô này")
    names: list[str] = Field(description="Mỗi người/mã số một phần tử; [] nếu ô trống")
    extra_text: str = Field(description='Chữ khác ngoài tên (ví dụ "14H-19H", "OFF"); "" nếu không có')
    unsure: bool = Field(description="true nếu chữ mờ/khó đọc/không chắc")


class Row(BaseModel):
    row_no: int = Field(description="Số thứ tự dòng dữ liệu, bắt đầu từ 1")
    position: str = Field(description="Nhãn cột VỊ TRÍ, lặp lại cho mọi dòng trong khối ô gộp")
    shift_code: str = Field(description='Mã ca, ví dụ "CN1_SH_Ca1"')
    work_hours: list[str] = Field(description="Mỗi khung giờ in trong ô là một phần tử")
    breakDuration: Optional[int] = Field(description="Số phút nghỉ ca, null nếu không có")
    cells: list[Cell] = Field(description="Đúng 7 phần tử theo thứ tự 7 cột ngày")


class Sheet(BaseModel):
    title: str = Field(description="Dòng tiêu đề trên cùng, nguyên văn")
    columns: list[Column] = Field(description="Đúng 7 cột ngày, từ trái sang phải")
    rows: list[Row] = Field(description="Mọi dòng dữ liệu, từ trên xuống dưới")


def day_label(value: object) -> str | None:
    s = re.sub(r"^THỨ\s*(\d)$", r"THỨ \1", clean(value).upper())
    s = "CHỦ NHẬT" if s in ("CN", "CHỦNHẬT") else s
    return s if s in WEEKDAYS else None


def parse_date(value: object) -> date | None:
    parts = re.split(r"\s*[/.\-]\s*", str(value or "").strip())
    if len(parts) != 3:
        return None
    try:
        p1, p2, p3 = int(parts[0]), int(parts[1]), int(parts[2])
        year = p3 if p3 >= 1000 else 2000 + p3
        if p1 > 12:
            day, month = p1, p2
        elif p2 > 12:
            month, day = p1, p2
        elif p3 < 100:
            month, day = p1, p2
        else:
            day, month = p1, p2
        return date(year, month, day)
    except ValueError:
        return None


def parse_hours(parts: list[str]) -> str:
    out = []
    for piece in (x for p in parts for x in re.split(r"\n|\*\*", str(p)) if x.strip()):
        p = re.sub(r"[.…\s]", "", piece).replace("–", "-").replace("—", "-")
        m = HOURS_RE.fullmatch(p)
        if not m:
            raise ValueError(f"unreadable hours {piece!r}")
        out.append(f"{int(m[1]):02d}:{m[2]}-" + (f"{int(m[3]):02d}:{m[4]}" if m[3] else ""))
    return " ** ".join(out)


def valid_name(name: str) -> bool:
    return 2 <= len(name) <= 40 and all(ch.isalnum() or ch in " ." for ch in name)


def _minutes(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:5])


def overlap_warnings(df: pd.DataFrame) -> list[str]:
    seen, out = set(), []
    for (d, name), g in df.groupby(["attendanceDate", "employeeNum"]):
        if len(g) < 2:
            continue
        items = [
            (code, _minutes(a), _minutes(b))
            for code, hours in zip(g.shiftAssigned, g.workPeriod, strict=False)
            for a, b in (r.split("-") for r in hours.split(" ** "))
            if b
        ]
        for i, (c1, s1, e1) in enumerate(items):
            for c2, s2, e2 in items[i + 1 :]:
                pair = frozenset((c1, c2))
                if c1 != c2 and s1 < e2 and s2 < e1 and (d, name, pair) not in seen:
                    seen.add((d, name, pair))
                    out.append(f"{name} on {d}: {c1} overlaps {c2}")
    return out


def load_employee_mapping(sheet_id: str, key_file: str) -> tuple[dict[str, str], dict[str, str]]:
    key_path = Path(key_file).expanduser()
    if not key_path.is_file():
        log.error("Google key file not found at %s", key_path)
        return {}, {}
    try:
        client = gspread.service_account(filename=str(key_path))
        sheet = client.open_by_key(sheet_id).worksheet("Sheet1")
        values = sheet.get_all_values()
        if not values:
            return {}, {}

        headers = [str(h).strip() for h in values[0]]
        if "employeeNum" not in headers or "employeeNickName" not in headers:
            log.error("Missing required columns 'employeeNum' or 'employeeNickName' in Google Sheet.")
            return {}, {}

        idx_num = headers.index("employeeNum")
        idx_nick = headers.index("employeeNickName")
        nick_to_id: dict[str, str] = {}
        id_to_nick: dict[str, str] = {}
        for row in values[1:]:
            emp_num = str(row[idx_num]).strip().upper() if idx_num < len(row) else ""
            nick_name = str(row[idx_nick]).strip().upper() if idx_nick < len(row) else ""
            if emp_num and nick_name:
                display_nick = clean(nick_name).upper()
                nick_to_id[make_lookup_key(display_nick)] = emp_num
                id_to_nick[emp_num] = display_nick
        return nick_to_id, id_to_nick
    except Exception:
        log.error("Failed to load employee mapping from Google Sheets:\n%s", traceback.format_exc())
        return {}, {}


def sheet_to_df(
    sheet: Sheet,
    pic: str,
    user: str,
    nick_to_id: dict[str, str],
    id_to_nick: dict[str, str],
) -> tuple[pd.DataFrame | None, list[str], list[str]]:
    errors: list[str] = []
    warns: list[str] = []

    m = TITLE_RE.search(unicodedata.normalize("NFC", str(sheet.title)).upper())
    if not m:
        return None, [f"cannot read branch/week from title {sheet.title!r}"], warns

    branch_raw = m.group("branch") or "TỔNG HỢP"
    branch, week_no = clean(branch_raw).upper(), int(m.group("week"))
    week = f"TUẦN {week_no}"

    day_date: dict[str, date] = {}
    for col in sheet.columns:
        label, d = day_label(col.weekday), parse_date(col.date)
        if label is None or d is None:
            errors.append(f"unreadable day column ({col.weekday!r}, {col.date!r})")
        elif d.weekday() != WEEKDAYS[label]:
            errors.append(f"date {col.date!r} is not a {label} (day/month swapped or misread)")
        elif label in day_date:
            errors.append(f"duplicate day column {label}")
        else:
            day_date[label] = d
    if len(day_date) != 7:
        errors.append(f"expected 7 valid day columns, got {len(day_date)}")
    if errors:
        return None, errors, warns

    days = sorted(day_date.values())
    if any((b - a).days != 1 for a, b in zip(days, days[1:], strict=False)):
        return None, ["day columns are not 7 consecutive dates"], warns
    if days[0].isocalendar()[1] != week_no:
        warns.append(f"title says {week} but {days[0]} is ISO week {days[0].isocalendar()[1]}")

    if not sheet.rows:
        return None, ["no data rows"], warns
    if [r.row_no for r in sheet.rows] != list(range(1, len(sheet.rows) + 1)):
        warns.append("row_no is not 1..N (a row may have been skipped)")

    records, last_pos, unsure, extras = [], "", [], 0
    prefixes: set[str] = set()

    for r in sheet.rows:
        tag = f"row {r.row_no}"
        code = remove_accents(clean(r.shift_code)).upper().replace(" ", "")
        if not CODE_RE.fullmatch(code):
            errors.append(f"{tag}: invalid shift code {r.shift_code!r}")
            continue

        prefixes.add(code.split("_")[0])
        pos = clean(r.position).upper()
        expected = POSITION_BY_CODE.get(code.split("_")[1].upper())
        if not pos:
            pos = expected or last_pos
        elif expected and pos != expected:
            warns.append(f"{tag}: position {pos!r} differs from code {code} (expected {expected!r})")
        last_pos = pos

        try:
            hours = parse_hours(r.work_hours)
        except ValueError as exc:
            errors.append(f"{tag} ({code}): {exc}")
            continue
        if not hours:
            warns.append(f"{tag} ({code}): no working hours read")

        labels = [day_label(c.weekday) for c in r.cells]
        if len(r.cells) != 7 or None in labels or len(set(labels)) != 7:
            errors.append(f"{tag} ({code}): expected 7 distinct day cells, got {len(r.cells)}")
            continue

        for cell_obj, label in zip(r.cells, labels, strict=False):
            if label is None:
                continue
            extras += bool(clean(cell_obj.extra_text))
            for raw in cell_obj.names:
                display_name = clean(raw).upper()
                if not display_name:
                    continue

                lookup_key = make_lookup_key(display_name)
                clean_id = display_name.replace(" ", "").upper()
                if clean_id.startswith(("PMK", "FM")) or clean_id in id_to_nick:
                    emp_num = clean_id
                    emp_nick = id_to_nick.get(clean_id, display_name)
                else:
                    emp_num = nick_to_id.get(lookup_key, "")
                    emp_nick = display_name
                    if not emp_num:
                        warns.append(
                            f"{tag} {label}: NickName '{raw}' (key: '{lookup_key}') not in mapping; kept raw name."
                        )
                        emp_num = display_name

                if not valid_name(emp_num):
                    errors.append(f"{tag} {label}: suspicious mapped ID {emp_num!r}")
                    continue
                if cell_obj.unsure:
                    unsure.append(f"{tag} {label} {display_name} -> {emp_num}")

                records.append(
                    {
                        "attendanceDate": day_date[label],
                        "employeeNum": emp_num,
                        "employeeNickName": emp_nick,
                        "week": week,
                        "workPosition": pos,
                        "shiftAssigned": code,
                        "branch": code[:3],
                        "extractedPicName": pic,
                        "executedBy": user,
                        "workPeriod": hours,
                        "breakDuration": r.breakDuration,
                    }
                )

    if errors:
        return None, errors, warns
    if not records:
        return None, ["no assignments found in the image"], warns

    if len(prefixes) > 1 or (BRANCH_PREFIX.get(branch) and prefixes != {BRANCH_PREFIX[branch]}):
        warns.append(f"shift-code prefixes {sorted(prefixes)} do not match branch {branch!r}")
    if unsure:
        warns.append(f"{len(unsure)} cell(s) flagged unsure by the model: {unsure[:6]}")
    if extras:
        warns.append(f"{extras} cell(s) contain extra text (e.g. partial hours/OFF) not stored")

    df = pd.DataFrame(records, columns=CSV_COLS)
    key = (
        df.attendanceDate.astype(str)
        + "|"
        + df.employeeNum.str.replace(" ", "")
        + "|"
        + df.shiftAssigned.str.replace(" ", "")
    )
    dup = int(key.duplicated().sum())
    if dup:
        warns.append(f"{dup} duplicate (date, ID, shift) assignment(s) collapsed")
        df = df[~key.duplicated()].reset_index(drop=True)
    warns.extend(overlap_warnings(df))
    return df, errors, warns


class ExtractionError(RuntimeError):
    pass


def extract(
    client,
    model: str,
    path: Path,
    user: str,
    attempts: int,
    raw_dir: Path,
    sha: str,
    nick_to_id: dict[str, str],
    id_to_nick: dict[str, str],
):
    with Image.open(path) as im:
        im.load()
        img = im.convert("RGB")
        if img.width < 2200:
            ratio = 2200 / img.width
            img = img.resize((int(img.width * ratio), int(img.height * ratio)), Image.Resampling.LANCZOS)
        img = ImageEnhance.Contrast(img).enhance(1.25).filter(ImageFilter.SHARPEN)

    if img.width < 900:
        log.warning("%s is only %d px wide; small text may be misread", path.name, img.width)

    known_nicks = ", ".join(sorted(set(id_to_nick.values())))
    prompt_text = (
        f"{PROMPT}\n\n"
        "DANH SÁCH NICKNAME THAM KHẢO (chỉ dùng để soi kỹ dấu thanh/dấu chấm nhỏ khi chữ in hoa bị mờ, "
        "TUYỆT ĐỐI KHÔNG tự ý đổi sang tên khác nếu ảnh viết khác):\n"
        f"{known_nicks}"
    )

    last = "unknown error"
    for attempt in range(1, attempts + 1):
        try:
            resp = client.models.generate_content(
                model=model,
                contents=[prompt_text, img],
                config=types.GenerateContentConfig(
                    temperature=0.0 if attempt == 1 else 0.3,
                    response_mime_type="application/json",
                    response_schema=Sheet,
                    max_output_tokens=16384,
                ),
            )
            raw = resp.text or ""
            raw_dir.mkdir(parents=True, exist_ok=True)
            (raw_dir / f"{path.stem}_{sha[:8]}.json").write_text(raw, encoding="utf-8")
            sheet = Sheet.model_validate_json(raw)
        except genai_errors.APIError as exc:
            last = f"API error {exc.code}: {exc}"
            if exc.code not in RETRYABLE:
                raise ExtractionError(f"Fatal API Error on {path.name}: {exc}") from exc
            wait = 60 * 2 ** (attempt - 1)
            log.warning("%s attempt %d/%d: %s - waiting %ds", path.name, attempt, attempts, last, wait)
            if attempt < attempts:
                time.sleep(wait)
            continue
        except ValueError:
            last = f"model returned invalid JSON:\n{traceback.format_exc()}"
            log.warning("%s attempt %d/%d: %s", path.name, attempt, attempts, last)
            continue

        df, errs, warns = sheet_to_df(sheet, path.name, user, nick_to_id, id_to_nick)
        if not errs:
            return df, warns
        last = "Validation Errors:\n- " + "\n- ".join(errs)
        log.warning("%s attempt %d/%d failed validation:\n%s", path.name, attempt, attempts, last)

    raise ExtractionError(f"Extraction definitively failed after {attempts} attempts. Last error:\n{last}")


DTYPES = {
    "employeeNum": NVARCHAR(100),
    "employeeNickName": NVARCHAR(100),
    "shiftAssigned": NVARCHAR(100),
    "branch": NVARCHAR(100),
    "extractedPicName": NVARCHAR(255),
    "executedBy": NVARCHAR(100),
    "attendanceDate": DATE(),
    "workPeriod": NVARCHAR(100),
    "workPosition": NVARCHAR(100),
    "week": NVARCHAR(50),
    "breakDuration": INT(),
}
CHANGED_COLS = ["branch", "workPeriod", "workPosition", "week", "extractedPicName", "employeeNickName", "breakDuration"]
DELETE_CLAUSE = (
    "WHEN NOT MATCHED BY SOURCE AND CAST(t.attendanceDate AS DATE) BETWEEN :d1 AND :d2 "
    "AND t.extractedPicName = :pic THEN DELETE"
)


def load_sqlserver(engine, df: pd.DataFrame, pic: str, guard: float) -> Counter:
    stg = f"{TABLE}_stg_{uuid.uuid4().hex[:8]}"
    scope = {"branch": df.branch.iloc[0], "d1": df.attendanceDate.min(), "d2": df.attendanceDate.max(), "pic": pic}
    changed = " OR ".join(
        f"ISNULL(CAST(t.[{c}] AS NVARCHAR(255)), N'') <> ISNULL(CAST(s.[{c}] AS NVARCHAR(255)), N'')"
        for c in CHANGED_COLS
    )
    with engine.begin() as conn:
        existing = (
            conn.execute(
                text(
                    f"SELECT COUNT(*) FROM dbo.[{TABLE}] "  # noqa: S608
                    "WHERE branch = :branch AND CAST(attendanceDate AS DATE) BETWEEN :d1 AND :d2 "
                    "AND extractedPicName = :pic"
                ),
                scope,
            ).scalar()
            or 0
        )
        allow_delete = existing == 0 or len(df) >= guard * existing
        if not allow_delete:
            log.warning(
                "%s: new extraction has %d rows vs %d already stored - removals NOT applied",
                pic,
                len(df),
                existing,
            )
        df.to_sql(stg, conn, schema="dbo", if_exists="replace", index=False, dtype=DTYPES)

        sql = f"""
        DECLARE @log TABLE (act NVARCHAR(10));
        MERGE INTO dbo.[{TABLE}] AS t
        USING (SELECT CAST(attendanceDate AS DATE) AS attendanceDate,
                      LTRIM(RTRIM(employeeNum)) AS employeeNum,
                      LTRIM(RTRIM(employeeNickName)) AS employeeNickName,
                      LTRIM(RTRIM(shiftAssigned)) AS shiftAssigned, branch, workPeriod, workPosition, week,
                      extractedPicName, executedBy, breakDuration
               FROM dbo.[{stg}]) AS s
        ON  CAST(t.attendanceDate AS DATE) = s.attendanceDate
        AND REPLACE(CAST(t.employeeNum AS NVARCHAR(255)), ' ', '') = REPLACE(s.employeeNum, ' ', '')
        AND REPLACE(CAST(t.shiftAssigned AS NVARCHAR(255)), ' ', '') = REPLACE(s.shiftAssigned, ' ', '')
        WHEN MATCHED AND ({changed}) THEN
            UPDATE SET t.branch = s.branch, t.workPeriod = s.workPeriod, t.workPosition = s.workPosition,
                       t.week = s.week, t.extractedPicName = s.extractedPicName, t.updatedDate = GETDATE(),
                       t.executedBy = s.executedBy, t.employeeNickName = s.employeeNickName,
                       t.breakDuration = s.breakDuration
        WHEN NOT MATCHED BY TARGET THEN
            INSERT (attendanceDate, employeeNum, employeeNickName, shiftAssigned, branch, extractedPicName,
                    executedBy, workPeriod, week, workPosition, breakDuration)
            VALUES (s.attendanceDate, s.employeeNum, s.employeeNickName, s.shiftAssigned, s.branch, s.extractedPicName,
                    s.executedBy, s.workPeriod, s.week, s.workPosition, s.breakDuration)
        {DELETE_CLAUSE if allow_delete else ""}
        OUTPUT $action INTO @log;
        SELECT act, COUNT(*) FROM @log GROUP BY act;
        """  # noqa: S608
        params = {"d1": scope["d1"], "d2": scope["d2"], "pic": scope["pic"]} if allow_delete else {}
        counts = Counter({act: n for act, n in conn.execute(text(sql), params).fetchall()})
        conn.execute(text(f"DROP TABLE dbo.[{stg}]"))
    return counts


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Schedule picture -> SQL Server")
    parser.add_argument("--clear-ledger", action="store_true", help="wipe the tracking history before running")
    parser.add_argument("run_id", nargs="?", type=int)
    parser.add_argument("from_date", nargs="?")
    parser.add_argument("to_date", nargs="?")
    parser.add_argument("schema", nargs="?", default="staging")
    parser.add_argument("log_dir", nargs="?")
    parser.add_argument("--dry-run", action="store_true", help="extract + validate only; write nothing to any database")
    parser.add_argument("--force", action="store_true", help="re-process images even if unchanged since last success")
    parser.add_argument("--only", help="process only this image file name")
    args, _unknown = parser.parse_known_args(argv)
    if not SCHEMA_RE.fullmatch(args.schema):
        parser.error(f"invalid schema name {args.schema!r}")
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%H:%M:%S",
    )

    need = ["GEMINI_API_KEY", "EMP_SHEET_ID", "GOOGLE_KEY_FILE", "IMAGE_FOLDER"]
    if not args.dry_run:
        need.extend(["MSSQL_SERVER", "MSSQL_DB", "MSSQL_USER", "MSSQL_PASSWORD"])
    missing = [var for var in need if not os.getenv(var)]
    if missing:
        log.error("Missing environment variables: %s", ", ".join(missing))
        return 2

    folder = Path(os.environ["IMAGE_FOLDER"]).expanduser()
    if not folder.is_dir():
        log.error("Image folder does not exist: %s", folder)
        return 2

    out_csv = Path(os.getenv("OUTPUT_CSV", str(folder.parent / "schedule_extract.csv"))).expanduser()
    raw_dir = Path(os.getenv("RAW_DIR", str(folder.parent / "raw_ai_output"))).expanduser()
    model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    attempts = int(os.getenv("MAX_ATTEMPTS", "3"))
    pause = float(os.getenv("API_PAUSE_SEC", "2"))
    guard = float(os.getenv("DELETE_GUARD", "0.5"))

    user = current_user()
    ledger_path = folder / ".processed_images.json"

    log.info("Loading employee mapping from Google Sheets...")
    nick_to_id, id_to_nick = load_employee_mapping(os.environ["EMP_SHEET_ID"], os.environ["GOOGLE_KEY_FILE"])
    if not nick_to_id:
        log.error("Failed to load employee mapping or mapping is empty.")
        return 2
    log.info("Loaded mapping for %d employees.", len(nick_to_id))

    if args.clear_ledger and ledger_path.exists():
        ledger_path.unlink()
        log.info("Ledger cleared; all images will be treated as new.")

    try:
        ledger = json.loads(ledger_path.read_text("utf-8"))
    except (OSError, ValueError):
        ledger = {}

    images = sorted(
        p
        for p in folder.iterdir()
        if p.suffix.lower() in IMAGE_EXT
        and not p.name.startswith((".", "~"))
        and (not args.only or p.name == args.only)
    )

    runlog = RunLog(None if args.dry_run else pg_url(), args.schema, args.run_id, target_table=TABLE, script_name=SCRIPT)
    runlog.start(user)
    log.info("Current Status: RUNNING (Run ID: %s)", runlog.run_id or "Local/Dry-Run")

    totals, failed, processed = Counter(), [], 0
    issues_log = []
    engine = None if args.dry_run else create_mssql_engine()
    fatal = None

    try:
        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        log.info("User: %s | model: %s | %d image(s) in %s", user, model, len(images), folder)
        for p in images:
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            if sha in ledger and not (args.force or args.dry_run):
                log.info("SKIP %s (unchanged since %s)", p.name, ledger[sha].get("at", "?"))
                continue
            if processed:
                time.sleep(pause)
            processed += 1
            log.info("=== %s", p.name)
            try:
                df, warns = extract(client, model, p, user, attempts, raw_dir, sha, nick_to_id, id_to_nick)
                for w in warns:
                    log.warning("%s: %s", p.name, w)
                    issues_log.append(
                        {"Timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "File Name": p.name, "Type": "WARNING", "Issue Details": w}
                    )

                if args.dry_run:
                    raw_dir.mkdir(parents=True, exist_ok=True)
                    df.to_csv(raw_dir / f"{p.stem}_{sha[:8]}.preview.csv", index=False, encoding="utf-8-sig")
                    log.info("DRY RUN ok: %d assignments (%s .. %s)", len(df), df.attendanceDate.min(), df.attendanceDate.max())
                    continue

                counts = load_sqlserver(engine, df, p.name, guard)
                totals.update(counts)
                new_file = not out_csv.exists()
                df[CSV_COLS].to_csv(out_csv, mode="a", header=new_file, index=False, encoding="utf-8-sig" if new_file else "utf-8")
                ledger[sha] = {"file": p.name, "rows": len(df), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=1), encoding="utf-8")
                log.info("OK %s: %d rows | %s", p.name, len(df), dict(counts))
            except Exception:
                failed.append(p.name)
                error_trace = traceback.format_exc()
                log.error("FAILED %s:\n%s", p.name, error_trace)
                issues_log.append(
                    {"Timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "File Name": p.name, "Type": "ERROR", "Issue Details": error_trace}
                )
    except KeyboardInterrupt:
        fatal = "interrupted"
    except Exception:
        fatal = traceback.format_exc()
        log.error("Fatal error:\n%s", fatal)
    finally:
        error = fatal or (f"failed images: {', '.join(failed)}" if failed else None)
        runlog.finish(totals, error)
        if engine is not None:
            engine.dispose()
        if runlog.engine is not None:
            runlog.engine.dispose()

        if issues_log:
            try:
                issues_df = pd.DataFrame(issues_log)
                excel_path = Path(os.getenv("ISSUES_EXCEL", str(folder.parent / "Sanity_Checks_Log.xlsx"))).expanduser()
                if excel_path.exists():
                    issues_df = pd.concat([pd.read_excel(excel_path), issues_df], ignore_index=True)
                issues_df.to_excel(excel_path, index=False, engine="openpyxl")
            except Exception:
                log.error("Failed to save issues to Excel:\n%s", traceback.format_exc())

    if fatal:
        return 130 if fatal == "interrupted" else 2
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
