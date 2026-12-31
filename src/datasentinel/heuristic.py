"""Deterministic investigator: segment drill-down without an LLM.

It serves two purposes: a zero-cost fallback when no API key is set, and a
*baseline* the Claude agent has to beat (or at least match) in the eval.
"""

from __future__ import annotations

from datetime import date, timedelta

import duckdb

from .checks import TABLES, Finding
from .report import Report

ACTIONS = {
    "volume": ["Check the upstream source/connector for outages or auth failures.",
               "Backfill the missing window once the source is healthy.",
               "Add an alert on per-source row counts, not just table totals."],
    "null_rate": ["Compare the producer's recent schema/contract changes for the affected source.",
                  "Quarantine or reprocess rows with the new nulls.",
                  "Add a not-null data contract on the column at ingestion."],
    "duplicates": ["Make the load idempotent (MERGE on the primary key or dedupe in staging).",
                   "Deduplicate the affected day and re-run downstream models.",
                   "Add a uniqueness test on the key to the pipeline."],
    "mean_shift": ["Check for a unit/currency/scale change in the producer for the affected source.",
                   "Quarantine the affected rows before they reach finance or BI.",
                   "Add a distribution-drift check per source system."],
}
HEADLINE = {
    "volume": "Row volume dropped",
    "null_rate": "Null rate spiked",
    "duplicates": "Duplicate keys appeared",
    "mean_shift": "Average value shifted",
}


def _baseline_range(day: date, baseline_days: int = 28, gap: int = 3) -> tuple[date, date]:
    end = day - timedelta(days=gap)
    return end - timedelta(days=baseline_days - 1), end


def _expr(f: Finding) -> str:
    key = TABLES[f.table]["key"]
    return {
        "volume": "COUNT(*)",
        "duplicates": f"COUNT(*) - COUNT(DISTINCT {key})",
        "null_rate": f"SUM(CASE WHEN {f.column} IS NULL THEN 1 ELSE 0 END)",
        "mean_shift": f"SUM({f.column})",
    }[f.check]


def segment_deltas(con: duckdb.DuckDBPyConnection, f: Finding, dim: str) -> list[tuple[str, float]]:
    """Per-segment change of the metric's daily total: anomaly day vs baseline daily average."""
    cfg = TABLES[f.table]
    t, expr = cfg["time"], _expr(f)
    day = date.fromisoformat(f.day)
    b0, b1 = _baseline_range(day)
    nb = (b1 - b0).days + 1
    sql = f"""
    WITH d AS (SELECT COALESCE(CAST({dim} AS VARCHAR), '<NULL>') AS seg, CAST({t} AS DATE) AS day,
                      {expr} AS m FROM {f.table} GROUP BY 1, 2)
    SELECT seg,
           COALESCE(SUM(CASE WHEN day = DATE '{day}' THEN m END), 0)
         - COALESCE(SUM(CASE WHEN day BETWEEN DATE '{b0}' AND DATE '{b1}' THEN m END), 0) / {nb}
    FROM d GROUP BY seg
    """
    return [(s, float(v)) for s, v in con.execute(sql).fetchall()]


def localize(con: duckdb.DuckDBPyConnection, f: Finding):
    """Find the (dimension, value) that explains most of the change; returns None if diffuse."""
    best = None
    for dim in TABLES[f.table]["dims"]:
        if dim == f.column:
            continue
        deltas = segment_deltas(con, f, dim)
        total = sum(abs(v) for _, v in deltas) or 1.0
        seg, v = max(deltas, key=lambda kv: abs(kv[1]))
        share = abs(v) / total
        cand = (share, abs(v), dim, seg, v)
        if best is None or cand[:2] > best[:2]:
            best = cand
    return best


def investigate(con: duckdb.DuckDBPyConnection, findings: list[Finding]) -> Report:
    if not findings:
        return Report("No anomalies detected", "info", "All monitored metrics are within their "
                      "normal range.", mode="heuristic")
    # Several findings usually share one cause (e.g. orders and payments both drop). Localize the
    # strongest few and lead with the one that points at a specific segment.
    candidates = [(f, localize(con, f)) for f in findings[:4]]
    top, loc = max(candidates, key=lambda c: (c[1][0] if c[1] else 0.0))
    if not loc or loc[0] < 0.55:
        top, loc = candidates[0]
    col = f".{top.column}" if top.column else ""
    evidence = [f.summary() for f in [top, *[f for f in findings if f is not top]][:5]]
    if loc and loc[0] >= 0.55:
        share, _, dim, seg, delta = loc
        cause = (f"{HEADLINE[top.check]} on `{top.table}{col}` starting {top.day} "
                 f"(observed {top.observed:.4g} vs baseline {top.baseline:.4g}). The change is "
                 f"concentrated in `{dim} = '{seg}'`, which accounts for {share:.0%} of the movement "
                 f"(delta {delta:+.4g}/day), pointing at that source rather than the whole table.")
        evidence.append(f"segment `{dim}='{seg}'` explains {share:.0%} of the {top.check} change")
        impact = f"Data from `{dim} = '{seg}'` in `{top.table}` is unreliable from {top.day}."
    else:
        cause = (f"{HEADLINE[top.check]} on `{top.table}{col}` starting {top.day}, but no single "
                 f"segment explains it; the cause is likely table-wide (pipeline or schema level).")
        impact = f"`{top.table}` is affected from {top.day}."
    return Report(
        title=f"{HEADLINE[top.check]} in {top.table}{col}",
        severity=top.severity,
        root_cause=cause,
        evidence=evidence,
        impact=impact,
        recommended_actions=ACTIONS[top.check],
        mode="heuristic",
    )
