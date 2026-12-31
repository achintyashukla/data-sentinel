"""Eval harness: inject known faults, run an investigator, score against ground truth.

Scores per scenario:
  detected  - a finding of the right check on the right table/column fired
  localized - the report names the true segment value (e.g. source_system = 'mobile_app')
Plus a healthy-warehouse run to measure false positives.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

import duckdb

from . import agent, heuristic
from .checks import run_checks
from .synth import SCENARIOS, build_warehouse


@dataclass
class CaseResult:
    scenario: str
    seed: int
    detected: bool
    localized: bool
    detail: str = ""


def run_case(scenario: str | None, seed: int, mode: str, workdir: Path, client=None) -> CaseResult:
    db = workdir / f"{scenario or 'healthy'}_{seed}.duckdb"
    sc = build_warehouse(db, scenario, seed=seed)
    con = duckdb.connect(str(db), read_only=True)
    try:
        findings = run_checks(con)
        if sc is None:  # healthy: success means *no* findings
            return CaseResult("healthy", seed, not findings, not findings,
                              f"{len(findings)} false positives")
        detected = any(f.check == sc.check and f.table == sc.table and
                       (sc.column is None or f.column == sc.column) for f in findings)
        if not findings:
            return CaseResult(sc.name, seed, False, False, "no findings")
        report = (agent.investigate(con, findings, client=client) if mode == "claude"
                  else heuristic.investigate(con, findings))
        localized = sc.segment_value.lower() in report.text()
        return CaseResult(sc.name, seed, detected, localized, report.title)
    finally:
        con.close()


def run_eval(mode: str = "heuristic", seeds: int = 3, client=None) -> list[CaseResult]:
    results: list[CaseResult] = []
    with tempfile.TemporaryDirectory() as tmp:
        for seed in range(1, seeds + 1):
            for name in [None, *SCENARIOS]:
                results.append(run_case(name, seed, mode, Path(tmp), client))
    return results


def summarize(results: list[CaseResult]) -> dict:
    n = len(results)
    return {
        "cases": n,
        "detection_rate": sum(r.detected for r in results) / n,
        "localization_rate": sum(r.localized for r in results) / n,
    }
