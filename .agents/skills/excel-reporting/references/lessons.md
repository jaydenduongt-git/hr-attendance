# Excel Reporting Template & Lessons (`PMK_THEME` Editorial Standard)

## Canonical Template Spec (`openpyxl`)
1. **Tab Order & Colors:** `Summary by Employee` -> `Detail by Employee` -> `Daily Detail` -> `Action Items` (`#0A7E5A` tab) -> `Dashboard` (`#1B4332` tab, placed at the end).
2. **Masthead & Logo:**
   - `showGridLines = False`, `Arial` typography throughout.
   - `76x76` px brand logo anchored at `A1` with `Row 1 = 32pt`, `Row 2 = 22pt`, `Row 3 = 10pt` (`Dashboard` banner: `Row 1 = 38pt`, `Row 2 = 24pt`, `Row 3 = 4pt` `#D4A338` gold bar). Title (`PHÚ MINH KHANG — <Report Title>`) & subtitle start in `B1:B2`.
3. **High-Contrast Gridlines & Alternating Rows:**
   - **Header (`34pt`):** `#1B4332` fill, `#FFFFFF` bold `10pt` text, `medium` `#1B4332` top + `medium` `#D4A338` gold bottom + `dotted` `#D1DFD8` vertical dividers.
   - **Data Rows (`24pt`, `23pt` collapsed details):** Alternating `#FFFFFF` / `#F5F8F6` light sage tint, `#000000` text, `indent=1` left/right padding, `thin` `#D1DFD8` horizontal bottom + `dotted` `#D1DFD8` vertical dividers.
   - **Entity Rollup (`26pt`):** `#FFFFFF` fill, `#1B4332` bold text, `medium` `#1B4332` top + `thin` `#D4A338` gold bottom.
   - **Totals (`28pt`):** `#FFFFFF` fill, `#1B4332` bold text, `thin` `#1B4332` top + `double` `#1B4332` accounting bottom.
4. **Dash-Zeros & Semantic Text Contrast (No Heavy Cell Shading):**
   - Number formats: `#,##0.00;(#,##0.00);"-"` and `#,##0;(#,##0);"-"`, dates `yyyy-mm-dd`, times `hh:mm`.
   - Status/exception emphasis via bold text: OK `#1B4332`, Warning/Late/Medium `#92400E`, Exception/High `#9B1C1C`.

## Data & Formula Lessons
- **ID-Only Grouping (`PMK00163` case):** Grouping by `(employeeNum, employeeName)` split one employee into two summary rows because of a dot typo (`T.T Le Trinh` vs `T.T. Le Trinh`). Always normalize and group strictly by canonical ID.
- **Collapsible `SUBTOTAL(9, ...)` Outlines:** Set `ws.sheet_properties.outlinePr.summaryBelow = False`, put `=SUBTOTAL(9, ...)` on each entity's header row above `outlineLevel = 1` detail rows, and use `=SUBTOTAL(9, ...)` on `GRAND TOTAL`.
- **Silent `IS NOT NULL` Exclusions:** Always compare unfiltered SQL row counts against exported Excel counts to surface excluded rows (e.g., `branch IS NULL`).
