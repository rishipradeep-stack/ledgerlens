"""CSV formula-injection neutralization for safe spreadsheet exports."""

import csv
import io

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: object) -> str:
    """Prefixes cells starting with formula triggers with a leading single quote."""
    if value is None:
        return ""
    text = str(value)
    if text.lstrip().startswith(FORMULA_PREFIXES):
        return f"'{text}"
    return text


def rows_to_safe_csv(rows: list[dict], columns: list[str]) -> str:
    """Serializes transaction dicts to CSV with formula-injection neutralization."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([sanitize_csv_cell(row.get(col)) for col in columns])
    return buf.getvalue()
