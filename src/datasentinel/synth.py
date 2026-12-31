"""Synthetic e-commerce warehouse with *known* injected incidents.

Because we inject each fault ourselves, we have ground truth. That is what makes
the investigator measurable (see ``evals.py``) instead of just demo-able.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb

SOURCES = {"web": 0.40, "mobile_app": 0.30, "pos": 0.20, "partner_api": 0.10}
CURRENCIES = ["USD", "EUR", "GBP"]
COUNTRIES = ["US", "DE", "FR", "GB", "IN"]
STATUSES = ["completed", "completed", "completed", "shipped", "refunded"]
END_DAY = date(2026, 1, 15)  # last day of data (inclusive)


@dataclass(frozen=True)
class Scenario:
    """A fault we inject, plus what a correct investigation must conclude."""

    name: str
    description: str
    check: str  # which check should fire
    table: str
    column: str | None
    segment_column: str  # where the fault is concentrated
    segment_value: str


SCENARIOS: dict[str, Scenario] = {
    s.name: s
    for s in [
        Scenario(
            "source_outage",
            "mobile_app stops sending orders for the last 2 days (upstream outage).",
            "volume", "orders", None, "source_system", "mobile_app",
        ),
        Scenario(
            "null_spike",
            "partner_api orders lose their country field for the last 2 days (schema change).",
            "null_rate", "orders", "country", "source_system", "partner_api",
        ),
        Scenario(
            "duplicate_load",
            "web orders are loaded twice on the last day (retry without idempotency).",
            "duplicates", "orders", "order_id", "source_system", "web",
        ),
        Scenario(
            "unit_shift",
            "pos amounts switch from dollars to cents for the last 2 days.",
            "mean_shift", "orders", "amount", "source_system", "pos",
        ),
    ]
}


def _pick(rng: random.Random, weights: dict[str, float]) -> str:
    return rng.choices(list(weights), weights=list(weights.values()))[0]


def _bulk_insert(con: duckdb.DuckDBPyConnection, table: str, rows: list[tuple]):
    """Load via a temp CSV + COPY: far faster than parameterised INSERTs in DuckDB."""
    import csv
    import os
    import tempfile

    fd, name = tempfile.mkstemp(suffix=".csv")
    try:
        with os.fdopen(fd, "w", newline="") as fh:
            csv.writer(fh).writerows(["" if v is None else v for v in r] for r in rows)
        con.execute(f"COPY {table} FROM '{name}' (FORMAT csv, HEADER false)")
    finally:
        os.unlink(name)


def build_warehouse(
    path: str | Path,
    scenario: str | None = None,
    seed: int = 7,
    days: int = 36,
    orders_per_day: int = 420,
) -> Scenario | None:
    """Create a DuckDB warehouse at ``path``. Returns the injected scenario (or None)."""
    sc = SCENARIOS[scenario] if scenario else None
    rng = random.Random(seed)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    con = duckdb.connect(str(path))
    con.execute(
        """CREATE TABLE orders(order_id BIGINT, customer_id INTEGER, order_ts TIMESTAMP,
           amount DOUBLE, currency VARCHAR, status VARCHAR, source_system VARCHAR, country VARCHAR)"""
    )
    con.execute(
        """CREATE TABLE payments(payment_id BIGINT, order_id BIGINT, paid_ts TIMESTAMP,
           method VARCHAR, amount DOUBLE)"""
    )
    start = END_DAY - timedelta(days=days - 1)
    orders, payments, oid, pid = [], [], 1, 1
    for d in range(days):
        day = start + timedelta(days=d)
        days_from_end = (END_DAY - day).days
        last2, last1 = days_from_end <= 1, days_from_end == 0
        n = int(orders_per_day * rng.uniform(0.93, 1.07) * (1.15 if day.weekday() >= 5 else 1.0))
        for _ in range(n):
            src = _pick(rng, SOURCES)
            if sc and sc.name == "source_outage" and last2 and src == "mobile_app":
                if rng.random() < 0.95:
                    continue
            ts = datetime.combine(day, datetime.min.time()) + timedelta(seconds=rng.randrange(86400))
            amount = round(rng.lognormvariate(3.6, 0.5), 2)
            if sc and sc.name == "unit_shift" and last2 and src == "pos":
                amount = round(amount * 100, 2)
            country = rng.choice(COUNTRIES)
            if sc and sc.name == "null_spike" and last2 and src == "partner_api":
                if rng.random() < 0.85:
                    country = None
            row = (oid, rng.randrange(1, 5000), ts, amount, rng.choice(CURRENCIES),
                   rng.choice(STATUSES), src, country)
            orders.append(row)
            payments.append((pid, oid, ts + timedelta(minutes=rng.randrange(1, 30)),
                             rng.choice(["card", "paypal", "bank"]), amount))
            if sc and sc.name == "duplicate_load" and last1 and src == "web":
                orders.append(row)  # same order_id loaded twice
            oid += 1
            pid += 1
    _bulk_insert(con, "orders", orders)
    _bulk_insert(con, "payments", payments)
    con.close()
    return sc
