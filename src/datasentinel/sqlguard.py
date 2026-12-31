"""Guardrails for model-written SQL.

Defence in depth: (1) the agent's DuckDB connection is opened read-only,
(2) this validator rejects anything that is not a single SELECT/WITH query,
and (3) results are row-capped before they go back to the model.
"""

from __future__ import annotations

import re

MAX_ROWS = 200

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|create|alter|attach|detach|copy|pragma|install|load|export|"
    r"import|call|set|reset|truncate|merge|grant|revoke|vacuum|checkpoint|"
    r"read_csv\w*|read_parquet|read_json\w*|read_text|read_blob|glob|parquet_scan|"
    r"sniff_csv|http\w*|s3|gcs)\b",
    re.IGNORECASE,
)


class UnsafeSQL(ValueError):
    pass


def _strip_comments_and_strings(sql: str) -> str:
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"'(?:[^']|'')*'", "''", sql)  # keep string shape, drop content


def validate_readonly(sql: str) -> str:
    """Return a safe, row-capped version of ``sql`` or raise ``UnsafeSQL``."""
    if not sql or not sql.strip():
        raise UnsafeSQL("empty query")
    cleaned = _strip_comments_and_strings(sql).strip().rstrip(";").strip()
    if ";" in cleaned:
        raise UnsafeSQL("only a single statement is allowed")
    if not re.match(r"^(select|with)\b", cleaned, re.IGNORECASE):
        raise UnsafeSQL("only SELECT / WITH queries are allowed")
    m = _FORBIDDEN.search(cleaned)
    if m:
        raise UnsafeSQL(f"keyword or function not allowed: {m.group(0)!r}")
    body = re.sub(r"--[^\n]*", " ", sql)
    body = re.sub(r"/\*.*?\*/", " ", body, flags=re.DOTALL).strip().rstrip(";")
    return f"SELECT * FROM ({body}) AS q LIMIT {MAX_ROWS}"
