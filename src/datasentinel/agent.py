"""Claude-powered incident investigator (manual tool-use loop).

The model gets a handful of small tools. It must finish by calling
``submit_report`` with a structured report, so there is no free-text parsing.
"""

from __future__ import annotations

import os

import duckdb

from .checks import Finding
from .report import Report
from .tools import TOOL_SCHEMAS, Toolbox

DEFAULT_MODEL = os.environ.get("DATASENTINEL_MODEL", "claude-opus-5-6")
MAX_TURNS = 12

SYSTEM = """You are a data incident investigator for an analytics warehouse (DuckDB).
Statistical checks have flagged anomalies. Find the ROOT CAUSE and report it.

Method:
1. Call get_findings, then inspect the schema.
2. Form a hypothesis and test it with run_sql: compare the anomalous day with earlier days,
   and break the metric down by categorical columns (source system, currency, status, country).
3. Prefer the narrowest explanation the data supports (a specific source or segment) and
   say so only if your numbers show it. If evidence is weak or conflicting, say that plainly.
4. Finish by calling submit_report with concrete numbers. Do not guess dates or values.

Rules: read-only SQL, one statement per query, keep result sets small."""


class AgentError(RuntimeError):
    pass


def _report_from(args: dict, usage: dict) -> Report:
    missing = [k for k in ("title", "severity", "root_cause") if not args.get(k)]
    if missing:
        raise ValueError(f"submit_report is missing: {missing}")
    return Report(
        title=str(args["title"]),
        severity=str(args["severity"]),
        root_cause=str(args["root_cause"]),
        evidence=[str(e) for e in args.get("evidence", [])],
        impact=str(args.get("impact", "")),
        recommended_actions=[str(a) for a in args.get("recommended_actions", [])],
        mode="claude",
        usage=usage,
    )


def investigate(
    con: duckdb.DuckDBPyConnection,
    findings: list[Finding],
    client=None,
    model: str = DEFAULT_MODEL,
    max_turns: int = MAX_TURNS,
    on_event=None,
) -> Report:
    """Run the agent loop. ``client`` is injectable so tests can pass a fake."""
    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    log = on_event or (lambda *_: None)
    toolbox = Toolbox(con, findings)
    messages = [{"role": "user", "content":
                 f"{len(findings)} anomalies were flagged. Investigate and submit a report."}]
    usage = {"input_tokens": 0, "output_tokens": 0, "turns": 0}

    for _ in range(max_turns):
        resp = client.messages.create(
            model=model, max_tokens=16000, system=SYSTEM, tools=TOOL_SCHEMAS, messages=messages
        )
        usage["input_tokens"] += getattr(resp.usage, "input_tokens", 0)
        usage["output_tokens"] += getattr(resp.usage, "output_tokens", 0)
        usage["turns"] += 1

        if resp.stop_reason == "refusal":
            raise AgentError("the model declined this request (stop_reason=refusal)")
        if resp.stop_reason != "tool_use":
            # Never run tool calls from a response that did not stop for tool use.
            raise AgentError(f"stopped before submitting a report: {resp.stop_reason}")

        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for block in (b for b in resp.content if b.type == "tool_use"):
            log("tool", block.name, block.input)
            if block.name == "submit_report":
                try:
                    return _report_from(block.input, usage)
                except ValueError as e:  # let the model fix an incomplete report
                    results.append({"type": "tool_result", "tool_use_id": block.id,
                                    "content": str(e), "is_error": True})
                    continue
            try:
                out = toolbox.call(block.name, block.input)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": out})
            except Exception as e:  # tool errors go back to the model, not up the stack
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": f"error: {e}", "is_error": True})
        messages.append({"role": "user", "content": results})

    raise AgentError(f"no report submitted within {max_turns} turns")
