"""The agent loop is tested with a scripted fake client, so CI needs no API key or network."""

from types import SimpleNamespace as NS

import pytest

from datasentinel import agent
from datasentinel.checks import run_checks


def tool_use(id_, name, **inp):
    return NS(type="tool_use", id=id_, name=name, input=inp)


def resp(blocks, stop="tool_use"):
    return NS(content=blocks, stop_reason=stop, usage=NS(input_tokens=10, output_tokens=5))


class FakeClient:
    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw["messages"][:])  # snapshot
        return self.script.pop(0)


REPORT = dict(title="mobile_app outage", severity="high",
              root_cause="mobile_app stopped sending orders on 2026-01-14",
              evidence=["orders/day for mobile_app fell from ~120 to ~6"],
              recommended_actions=["restart the connector"])


def test_agent_runs_tools_then_submits(make_db):
    con, _ = make_db("source_outage", 1)
    fake = FakeClient([
        resp([tool_use("t1", "get_findings")]),
        resp([tool_use("t2", "run_sql",
                       sql="SELECT source_system, COUNT(*) n FROM orders GROUP BY 1")]),
        resp([tool_use("t3", "submit_report", **REPORT)]),
    ])
    report = agent.investigate(con, run_checks(con), client=fake)
    assert report.mode == "claude" and "mobile_app" in report.root_cause
    assert report.usage["turns"] == 3
    last_results = fake.calls[2][-1]["content"]  # tool results sent back after run_sql
    assert "mobile_app" in last_results[0]["content"] and "is_error" not in last_results[0]


def test_unsafe_sql_is_rejected_and_reported_to_model(make_db):
    con, _ = make_db("source_outage", 1)
    fake = FakeClient([
        resp([tool_use("t1", "run_sql", sql="DROP TABLE orders")]),
        resp([tool_use("t2", "submit_report", **REPORT)]),
    ])
    agent.investigate(con, run_checks(con), client=fake)
    result = fake.calls[1][-1]["content"][0]
    assert result["is_error"] and "rejected by SQL guard" in result["content"]
    assert con.execute("SELECT COUNT(*) FROM orders").fetchone()[0] > 0  # untouched


def test_incomplete_report_is_sent_back_for_repair(make_db):
    con, _ = make_db("source_outage", 1)
    bad = {**REPORT, "root_cause": ""}
    fake = FakeClient([resp([tool_use("t1", "submit_report", **bad)]),
                       resp([tool_use("t2", "submit_report", **REPORT)])])
    assert agent.investigate(con, run_checks(con), client=fake).title == "mobile_app outage"
    assert fake.calls[1][-1]["content"][0]["is_error"]


@pytest.mark.parametrize("stop", ["refusal", "max_tokens", "end_turn"])
def test_non_tool_stops_raise_and_run_nothing(make_db, stop):
    con, _ = make_db("source_outage", 1)
    fake = FakeClient([resp([tool_use("t1", "run_sql", sql="SELECT 1")], stop=stop)])
    with pytest.raises(agent.AgentError):
        agent.investigate(con, run_checks(con), client=fake)


def test_turn_limit(make_db):
    con, _ = make_db("source_outage", 1)
    fake = FakeClient([resp([tool_use(f"t{i}", "list_tables")]) for i in range(5)])
    with pytest.raises(agent.AgentError, match="no report"):
        agent.investigate(con, run_checks(con), client=fake, max_turns=3)
