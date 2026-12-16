"""Descriptive quality diagnostics. Never silently drop or invent transactions."""
import pandas as pd


def quality_summary(data, original, mapping):
    """Report exact duplicate rows and missing/invalid mapped values after validation."""
    columns = []
    rows = len(original)
    duplicate_rows = int(original.duplicated().sum())
    blank_counts = {}
    for field, source in mapping.items():
        blank_counts[field] = int(original[source].str.strip().eq("").sum())
    invalid_dates = None
    date_missing = None
    if "Date" in data:
        dates = pd.to_datetime(data["Date"], errors="coerce", format="mixed", utc=True)
        date_missing = blank_counts["Date"]
        invalid_dates = int(dates.isna().sum()) - date_missing
    for field in ("CustomerID", "Product", "Quantity", "Price", "Date"):
        if field not in mapping:
            columns.append(dict(field=field, source=None, missing=None, invalid=None))
        else:
            columns.append(dict(field=field, source=mapping[field], missing=blank_counts[field],
                                invalid=invalid_dates if field == "Date" else 0))
    issues = bool(duplicate_rows or sum(blank_counts.values()) or invalid_dates
                  or "Date" not in mapping or "Price" not in mapping)
    return dict(rows=rows, source_columns=len(original.columns), mapped_columns=len(mapping),
                duplicate_rows=duplicate_rows, missing_cells=sum(blank_counts.values()),
                missing_dates=date_missing, invalid_dates=invalid_dates,
                undated_rows=(date_missing + invalid_dates) if date_missing is not None else None,
                return_rows=int(data["Quantity"].lt(0).sum()),
                zero_quantity_rows=int(data["Quantity"].eq(0).sum()),
                review=issues, columns=columns)
