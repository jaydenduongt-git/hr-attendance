---
name: excel-reporting
description: Design, build, and verify world-class Excel (.xlsx) workbooks with 3-tab summary/rollup/detail layouts, ID-only grouping, unit conversion, openpyxl styling, and SQL-to-Excel parity checks. Use when exporting formatted Excel reports.
---

# Excel Reporting

Use this skill whenever generating or updating formatted `.xlsx` workbooks from SQL or analytical datasets.

## Workflow

1. **Multi-Tab Template Order:** `Summary` (1 row per entity, period column first, dynamic `=SUM(...)`/`=COUNTA(...)` `TOTAL`), `Detail Rollup` (per-entity bold `=SUBTOTAL(9, ...)` row above `outlineLevel=1` collapsible details + `GRAND TOTAL` `=SUBTOTAL(9, ...)`), `Daily Detail` (flat filterable table), `Action Items` (owner-assigned prioritized table), and `Dashboard` (at the end, with live KPIs & charts).
2. **Group by Immutable ID Only:** Normalize and group rollups by canonical ID (e.g., `employeeNum`), never `(ID, Name)`, so punctuation/spacing variants never split one entity into duplicate rows.
3. **Explicit Units & Period Context:** Put the period (`Ngày Làm`) first in `Summary`, convert minute totals to hours (`/ 60.0`, rounded to 2 decimals) when requested, and label headers unambiguously.
4. **Canonical `PMK_THEME` Editorial Template (`openpyxl`):** See `references/lessons.md` for exact hex/borders:
   - **Masthead & Logo:** `Arial` font, `showGridLines = False`, `76x76` px logo in `A1` (`32pt`/`22pt`/`10pt` spacer), title/subtitle in `B1:B2`.
   - **Gridlines & Contrast:** `#1B4332` header (`#FFFFFF` bold, `#D4A338` gold bottom), crisp `#FFFFFF` / `#F5F8F6` light zebra rows (`24pt` height, `indent=1`), `#D1DFD8` horizontal + `dotted` vertical dividers, `double` `#1B4332` total underline, dash-zeros (`#,##0.00;(#,##0.00);"-"`), and bold text accents (`#1B4332` OK, `#92400E` late/warn, `#9B1C1C` exception/high) without heavy cell shading.
5. **Parity & Filter Gate:** Reconcile `SQL` ↔ `Summary` ↔ `Detail` counts and totals after export, report any `WHERE ... IS NOT NULL` exclusions, and add unit tests verifying tabs, `SUBTOTAL`, logos, and `outlineLevel`.

## Boundaries

Do not fabricate totals, silently drop `NULL` rows without reporting them, or commit `.xlsx` artifacts unless requested.

## Completion

Report output `.xlsx` path, tab structure, exact row/total parity counts, filtered/exception rows, and unit test results.

## Handoff

Hand off upstream query/schema changes to `sql-engineering` and Python pipeline wiring to `python-engineering`.

## Learning

Record verified Excel formatting or parity edge cases in `references/lessons.md`.

## Evidence Rule

- Never assume unverified state; cite only observed SQL/Excel counts, sheet names, and post-edit test output.
