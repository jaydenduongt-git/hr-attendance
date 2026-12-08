---
name: excel-reporting
description: Design, build, and verify world-class Excel (.xlsx) workbooks with 3-tab summary/rollup/detail layouts, ID-only grouping, unit conversion, openpyxl styling, and SQL-to-Excel parity checks. Use when exporting formatted Excel reports.
---

# Excel Reporting

Use this skill whenever generating or updating formatted `.xlsx` workbooks from SQL or analytical datasets.

## Workflow

1. **Three-Tab Architecture:** Include (a) `Summary` (1 row per entity, period column first, dynamic `=SUM(...)` / `=COUNTA(...)` `TOTAL` row), (b) `Detail Rollup` (per-entity bold rollup row using `=SUBTOTAL(9, ...)` above `outlineLevel=1` collapsible detail rows + `GRAND TOTAL` `=SUBTOTAL(9, ...)`), and (c) `Daily/Flat Detail` (filterable table without subtotals).
2. **Group by Immutable ID Only:** Normalize and group rollups by canonical ID (e.g., `employeeNum`), never `(ID, Name)`, so punctuation or spacing variants in names never split one entity into multiple rows.
3. **Explicit Units & Period Context:** Put the period (`Ngày Làm` / date range) in `Summary`, convert minute totals to hours (`/ 60.0`, rounded to 2 decimals) when requested, and label headers unambiguously.
4. **Artistic Cell Coloring & Hierarchy (`openpyxl`):** Apply a restrained, high-contrast executive palette (see `references/lessons.md`):
   - **Structure:** Dark Navy Header (`#1F4E78` + `#FFFFFF` bold text), Soft Slate Group Rollup (`#D9E1F2`), Cool Mist Grand Total (`#E9EDF4` + `#1F4E78` borders), subtle Zebra Rows (`#F7F9FC`), thin `#D9E1F2` gridlines.
   - **Semantic Status Fills (pastel, dark `#1A1A1A` text for readability):** Good/OK (`#E2EFDA`), Warning/Late (`#FFF2CC`), Exception/Alert (`#FCE4D6`). Never use neon/oversaturated fills on data cells.
   - **Layout & Formats:** `freeze_panes`, `auto_filter`, `yyyy-mm-dd` / `hh:mm` / `#,##0` / `#,##0.00`, auto-fitted widths, and landscape `fitToWidth = 1`.
5. **Parity & Filter Gate:** Reconcile `SQL` ↔ `Summary` ↔ `Detail` row counts and totals after export, and report any rows excluded by `WHERE ... IS NOT NULL` filters. Add unit tests verifying sheet names, `SUBTOTAL`, and `outlineLevel`.

## Boundaries

Do not fabricate unverified totals, silently drop `NULL` filter rows without reporting them, or commit generated `.xlsx` artifacts containing sensitive business data unless explicitly requested.

## Completion

Report output `.xlsx` path, tab structure, exact row/total parity counts, any filtered/exception rows, and unit test results.

## Handoff

Hand off upstream query/schema changes to `sql-engineering` and Python pipeline wiring to `python-engineering`.

## Learning

Record verified Excel formatting or parity edge cases in `references/lessons.md`.

## Evidence Rule

- Cite only observed SQL/Excel counts, sheet names, and post-edit test output.
