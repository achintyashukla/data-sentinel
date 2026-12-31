# DataSentinel

**An AI incident investigator for data pipelines.**
Statistical checks flag *that* something is wrong with a warehouse; a Claude agent works out *why*, by
running guarded, read-only SQL, and files a structured incident report.

```
 warehouse ──► checks (robust z-scores) ──► findings ──► investigator ──► incident report
 (DuckDB)      volume · nulls ·                         │  Claude agent (tool use)
               duplicates · drift                       │  or deterministic baseline
```

## Why this exists

Alerting tells you a number moved. The slow part is the next hour: slicing by source, currency, day,
comparing against last week. This project automates that loop and, importantly, **measures** it.

- **Data engineering:** daily metric series, robust (median/MAD) anomaly detection with weekday
  seasonality, partial-day handling, segment drill-down.
- **AI engineering:** a tool-using agent with a small tool surface, a mandatory structured
  `submit_report` exit, SQL guardrails, and an eval harness with injected ground truth.

## Quick start

```bash
pip install -e ".[dev]"

datasentinel demo --scenario source_outage     # builds a faulty warehouse, then investigates it
datasentinel eval                              # score the offline baseline on 4 faults + healthy
pytest -q                                      # 38 tests, no network or API key required
```

With `ANTHROPIC_API_KEY` set, `--mode auto` uses Claude; without it, a deterministic baseline runs.
Force one with `--mode claude|heuristic`. Override the model with `DATASENTINEL_MODEL`
(default `claude-opus-5-6`).

```
$ datasentinel demo --scenario source_outage --mode heuristic
# Incident: Row volume dropped in orders
## Root cause
Row volume dropped on `orders` starting 2026-01-14 (observed 281 vs baseline 410). The change is
concentrated in `source_system = 'mobile_app'`, which accounts for 79% of the movement ...
```

## Injected faults (ground truth)

| Scenario | What is injected | Expected check |
|---|---|---|
| `source_outage` | `mobile_app` orders drop ~95% for 2 days | `volume` |
| `null_spike` | `partner_api` loses `country` for 2 days | `null_rate` |
| `duplicate_load` | `web` orders loaded twice on the last day | `duplicates` |
| `unit_shift` | `pos` amounts switch dollars to cents | `mean_shift` |

Scoring: **detected** (right check on the right table/column) and **localized** (the report names the
true segment, e.g. `mobile_app`). A healthy warehouse must produce zero findings.

## How the agent is kept safe

| Risk | Mitigation |
|---|---|
| Model writes or deletes data | Connection opened `read_only=True` |
| Model runs something clever | `sqlguard` allows one `SELECT/WITH` only; blocks DDL/DML, `COPY`, `ATTACH`, `PRAGMA`, file/URL readers |
| Huge result sets | Wrapped in `LIMIT 200`, output char-capped |
| Runs tool calls from a truncated or refused turn | Tools execute only when `stop_reason == "tool_use"` |
| Free-text report parsing | Report must come through the `submit_report` tool; incomplete reports are returned to the model to fix |
| Runaway loops | Hard turn limit; token usage reported |

## Eval results

Offline baseline over 4 seeds x (4 faults + healthy) = 20 cases:
**detection 100%, localization 100%, 0 false positives.**
This is a *synthetic* benchmark with faults concentrated in one segment, so treat it as a regression
test for the pipeline, not a claim about real-world accuracy. The point of `datasentinel eval --mode claude`
is to compare the agent against this baseline on harder, messier faults; I have not published agent
numbers because they depend on the model and prompts you run.

## Layout

```
src/datasentinel/
  synth.py      synthetic warehouse + fault injection (ground truth)
  checks.py     robust z-score checks: volume, null rate, duplicates, mean shift
  heuristic.py  deterministic segment drill-down (baseline + offline fallback)
  agent.py      Claude tool-use loop
  tools.py      get_findings, list_tables, describe_table, run_sql, submit_report
  sqlguard.py   read-only SQL validation
  evals.py      scoring against injected faults
  report.py     report model + markdown
tests/          38 tests; agent loop tested with a scripted fake client
```

## Roadmap

- Point the checks at BigQuery/Snowflake via a small connector interface
- Lineage-aware investigation (follow a bad column upstream)
- Harder eval scenarios (multi-factor faults, red herrings) and a prompt/effort sweep
- Slack/Jira output of the incident report

## License

MIT
