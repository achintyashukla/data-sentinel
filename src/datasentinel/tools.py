"""The tool surface the Claude agent gets: small, read-only, and guarded."""

from __future__ import annotations

import json

import duckdb

from .checks import Finding
from .sqlguard import UnsafeSQL, validate_readonly

MAX_CHARS = 12_000

TOOL_SCHEMAS = [
    {
        "name": "get_findings",
        "description": "List the anomalies the statistical checks flagged (check, table, column, "
                       "worst day, observed vs baseline, robust z-score). Start here.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_tables",
        "description": "List tables in the warehouse with their row counts.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "describe_table",
        "description": "Columns and types of one table.",
        "input_schema": {
            "type": "object",
            "properties": {"table": {"type": "string"}},
            "required": ["table"],
            "additionalProperties": False,
        },
    },
    {
        "name": "run_sql",
        "description": "Run ONE read-only DuckDB SELECT/WITH query (max 200 rows returned). Use it "
                       "to drill into segments (GROUP BY source_system, currency, ...) and compare "
                       "the anomalous day with earlier days. Writes and file access are rejected.",
        "input_schema": {
            "type": "object",
            "properties": {"sql": {"type": "string"}},
            "required": ["sql"],
            "additionalProperties": False,
        },
    },
    {
        "name": "submit_report",
        "description": "Finish the investigation. Call exactly once, when you can name the root "
                       "cause and back it with query evidence.",
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "severity": {"type": "string", "enum": ["info", "medium", "high", "critical"]},
                "root_cause": {"type": "string",
                               "description": "Name the specific table, column, segment value and "
                                              "start date. Say if you are unsure."},
                "evidence": {"type": "array", "items": {"type": "string"},
                             "description": "Concrete numbers from your queries."},
                "impact": {"type": "string"},
                "recommended_actions": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["title", "severity", "root_cause", "evidence", "recommended_actions"],
            "additionalProperties": False,
        },
    },
]


class Toolbox:
    def __init__(self, con: duckdb.DuckDBPyConnection, findings: list[Finding]):
        self.con = con
        self.findings = findings

    def call(self, name: str, args: dict) -> str:
        """Execute a (non-terminal) tool. Raises on bad input so the caller can flag is_error."""
        if name == "get_findings":
            return json.dumps([f.to_dict() for f in self.findings], default=str)
        if name == "list_tables":
            rows = []
            for (t,) in self.con.execute("SHOW TABLES").fetchall():
                n = self.con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                rows.append({"table": t, "rows": n})
            return json.dumps(rows)
        if name == "describe_table":
            table = str(args.get("table", ""))
            known = {t for (t,) in self.con.execute("SHOW TABLES").fetchall()}
            if table not in known:
                raise ValueError(f"unknown table {table!r}; known: {sorted(known)}")
            cols = self.con.execute(f'DESCRIBE "{table}"').fetchall()
            return json.dumps([{"column": c[0], "type": c[1]} for c in cols])
        if name == "run_sql":
            try:
                safe = validate_readonly(str(args.get("sql", "")))
            except UnsafeSQL as e:
                raise ValueError(f"rejected by SQL guard: {e}") from e
            cur = self.con.execute(safe)
            cols = [d[0] for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            return json.dumps(rows, default=str)[:MAX_CHARS]
        raise ValueError(f"unknown tool {name!r}")
