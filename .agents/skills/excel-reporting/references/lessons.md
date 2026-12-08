# Excel Reporting Lessons

- **ID-Only Grouping (`PMK00163` case):** Grouping by `(employeeNum, employeeName)` split one employee into two summary rows because of a dot typo (`T.T Le Trinh` vs `T.T. Le Trinh`). Always normalize and group strictly by canonical ID.
- **Collapsible `SUBTOTAL(9, ...)` Outlines:** Set `ws.sheet_properties.outlinePr.summaryBelow = False`, put `=SUBTOTAL(9, ...)` on each entity's header row above `outlineLevel = 1` detail rows, and use `=SUBTOTAL(9, ...)` on the `GRAND TOTAL` row so Excel automatically skips nested subtotals.
- **Silent `IS NOT NULL` Exclusions:** Always compare unfiltered SQL row counts against exported Excel counts to surface excluded rows (e.g., `branch IS NULL`).
