"""Command line: generate | scan | investigate | demo | eval."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import duckdb

from . import agent, heuristic
from .checks import run_checks
from .evals import run_eval, summarize
from .synth import SCENARIOS, build_warehouse

DEFAULT_DB = "data/warehouse.duckdb"


def _connect(db: str) -> duckdb.DuckDBPyConnection:
    if not Path(db).exists():
        sys.exit(f"warehouse not found: {db} (run `datasentinel generate` first)")
    return duckdb.connect(db, read_only=True)  # the agent can never write


def _pick_mode(mode: str) -> str:
    if mode == "auto":
        return "claude" if os.environ.get("ANTHROPIC_API_KEY") else "heuristic"
    return mode


def _investigate(con, findings, mode: str):
    mode = _pick_mode(mode)
    if mode == "claude":
        try:
            return agent.investigate(
                con, findings,
                on_event=lambda kind, name, inp: print(f"  [{kind}] {name} {json.dumps(inp)[:140]}"))
        except agent.AgentError as e:
            sys.exit(f"agent failed: {e}")
    return heuristic.investigate(con, findings)


def cmd_generate(a):
    sc = build_warehouse(a.db, a.scenario, seed=a.seed)
    print(f"wrote {a.db}" + (f" with injected fault: {sc.name} - {sc.description}" if sc else ""))


def cmd_scan(a):
    con = _connect(a.db)
    findings = run_checks(con)
    if a.json:
        print(json.dumps([f.to_dict() for f in findings], indent=2))
    else:
        print("\n".join(f.summary() for f in findings) or "no anomalies")


def cmd_investigate(a):
    con = _connect(a.db)
    findings = run_checks(con)
    print(f"{len(findings)} findings; investigating ({_pick_mode(a.mode)})...")
    print(_investigate(con, findings, a.mode).to_markdown())


def cmd_demo(a):
    sc = build_warehouse(a.db, a.scenario, seed=a.seed)
    print(f"Injected fault (hidden from the investigator): {sc.name} - {sc.description}\n")
    cmd_investigate(argparse.Namespace(db=a.db, mode=a.mode))


def cmd_eval(a):
    results = run_eval(a.mode, a.seeds)
    for r in results:
        print(f"{r.scenario:<15} seed={r.seed} detected={r.detected!s:<5} "
              f"localized={r.localized!s:<5} {r.detail}")
    print(json.dumps(summarize(results), indent=2))


def main(argv=None):
    p = argparse.ArgumentParser(prog="datasentinel", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, **kw):
        sp = sub.add_parser(name, **kw)
        sp.set_defaults(fn=fn)
        return sp

    g = add("generate", cmd_generate, help="create a synthetic warehouse")
    g.add_argument("--db", default=DEFAULT_DB)
    g.add_argument("--scenario", choices=sorted(SCENARIOS))
    g.add_argument("--seed", type=int, default=7)

    s = add("scan", cmd_scan, help="run statistical checks")
    s.add_argument("--db", default=DEFAULT_DB)
    s.add_argument("--json", action="store_true")

    i = add("investigate", cmd_investigate, help="find the root cause of flagged anomalies")
    i.add_argument("--db", default=DEFAULT_DB)
    i.add_argument("--mode", choices=["auto", "claude", "heuristic"], default="auto")

    d = add("demo", cmd_demo, help="generate a faulty warehouse and investigate it")
    d.add_argument("--scenario", choices=sorted(SCENARIOS), default="source_outage")
    d.add_argument("--db", default=DEFAULT_DB)
    d.add_argument("--seed", type=int, default=7)
    d.add_argument("--mode", choices=["auto", "claude", "heuristic"], default="auto")

    e = add("eval", cmd_eval, help="score an investigator against injected ground truth")
    e.add_argument("--mode", choices=["claude", "heuristic"], default="heuristic")
    e.add_argument("--seeds", type=int, default=3)

    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
