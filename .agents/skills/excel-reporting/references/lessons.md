# Excel Reporting Lessons & `PMK_THEME` Palette

## Shared Email & Excel Palette (`PMK_THEME`)
1. **Structural Hierarchy (`Arial` font, `showGridLines = False`):**
   - **Title & Subtitle:** `#1B4332` (Dark Green) bold title; `#4A5550` (Muted Slate) italic subtitle.
   - **Table Header:** `#1B4332` (Dark Green) with `#FFFFFF` bold text, `#2D6A4F` border, and `#D4A338` (Gold) bottom accent.
   - **Sub-banner / Tab Color:** `#0A7E5A` (Primary Green).
   - **Entity Rollup / Group Header & Zebra:** `#E8F3EE` (Pale Green) with `#1B4332`/`#2D6A4F` borders.
   - **Grand Total Row:** `#F7F8F7` (Neutral Light) with `#1A1A1A` bold text and medium `#2D6A4F` top/bottom borders.
   - **Data Borders:** `#D1DFD8` (thin). Never use gold (`#D4A338`) as a background for white text.
2. **Semantic Status Fills (Always Pastel + Dark `#1A1A1A` Text):**
   - **Ready / OK:** `#E2EFDA` (Soft Sage Green)
   - **Warning / Late / Attention:** `#FFF2CC` (Warm Cream Amber)
   - **Blocked / Exception / Missing:** `#FCE4D6` (Soft Coral Peach)

## Data & Formula Lessons
- **ID-Only Grouping (`PMK00163` case):** Grouping by `(employeeNum, employeeName)` split one employee into two summary rows because of a dot typo (`T.T Le Trinh` vs `T.T. Le Trinh`). Always normalize and group strictly by canonical ID.
- **Collapsible `SUBTOTAL(9, ...)` Outlines:** Set `ws.sheet_properties.outlinePr.summaryBelow = False`, put `=SUBTOTAL(9, ...)` on each entity's header row above `outlineLevel = 1` detail rows, and use `=SUBTOTAL(9, ...)` on the `GRAND TOTAL` row so Excel automatically skips nested subtotals.
- **Silent `IS NOT NULL` Exclusions:** Always compare unfiltered SQL row counts against exported Excel counts to surface excluded rows (e.g., `branch IS NULL`).
