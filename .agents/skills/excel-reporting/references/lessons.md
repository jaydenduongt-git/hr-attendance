# Excel Reporting Lessons & Executive Color Palette

## Cell-Coloring Design Rules (Visual Hierarchy & Readability)
1. **Restrained 3-Tier Structural Hierarchy:**
   - **Table Header:** `#1F4E78` (Deep Navy) with `#FFFFFF` bold text.
   - **Entity Rollup / Group Header:** `#D9E1F2` (Soft Steel Blue) with `#1A1A1A` bold text and medium `#1F4E78` top/bottom borders.
   - **Grand Total Row:** `#E9EDF4` (Cool Mist) with `#1A1A1A` bold text and medium `#1F4E78` top/bottom borders.
   - **Alternating Data Rows (Zebra):** `#F7F9FC` (Ultra-Light Tint) vs `#FFFFFF` with `#D9E1F2` thin borders so eyes track wide rows effortlessly.
2. **Semantic Status Fills (Always Pastel + Dark `#1A1A1A` Text for WCAG Contrast):**
   - **OK / On-Target / Positive:** `#E2EFDA` (Soft Sage Green)
   - **Warning / Late / Attention:** `#FFF2CC` (Warm Cream Amber)
   - **Exception / Error / Missing:** `#FCE4D6` (Soft Coral Peach)
   - Never color entire columns with saturated primaries; highlight only the specific status/metric cell or exception row so anomalies pop immediately.

## Data & Formula Lessons
- **ID-Only Grouping (`PMK00163` case):** Grouping by `(employeeNum, employeeName)` split one employee into two summary rows because of a dot typo (`T.T Le Trinh` vs `T.T. Le Trinh`). Always normalize and group strictly by canonical ID.
- **Collapsible `SUBTOTAL(9, ...)` Outlines:** Set `ws.sheet_properties.outlinePr.summaryBelow = False`, put `=SUBTOTAL(9, ...)` on each entity's header row above `outlineLevel = 1` detail rows, and use `=SUBTOTAL(9, ...)` on the `GRAND TOTAL` row so Excel automatically skips nested subtotals.
- **Silent `IS NOT NULL` Exclusions:** Always compare unfiltered SQL row counts against exported Excel counts to surface excluded rows (e.g., `branch IS NULL`).
