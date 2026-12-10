# Lessons

Mistakes and fixes, so they are not repeated. Add one after every correction.

## A sheet's grid size is not its row count (2026-12-09)
Quoted the Myjobscotland and Civil Service tabs' grid sizes as row counts (1,135 / 996); the real numbers
were 332 names and 300 codes. Count non-blank rows of the key column, never the sheet's dimensions.

## Check the current master tab, not a legacy tab in the same workbook (2026-12-10)
Claimed two ATS accounts routed differently from the old "Organisation list" tab; the live data is in
Master_Client_List / Master_Client_Mapping. Name the tab you read, and read the master ones.

## pandas 3 turns None back into NaN through Series.map (2026-12-10)
`df[col].map(clean)` on a string column gives NaN, not None, for blanks on pandas 3, so
`(value or "").startswith(...)` crashed on a float. Build cleaned values as plain lists
(`[clean(v) for v in col]`) and test blanks with `pd.isna`, never `is None`.
