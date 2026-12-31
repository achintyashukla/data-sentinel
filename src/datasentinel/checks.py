"""Statistical data-quality checks over daily metric time series.

Each check turns a table into a daily metric series, then flags recent days that
deviate from a trailing baseline using a *robust* z-score (median / MAD), which
is not thrown off by weekday seasonality or a few earlier outliers.
"""

from __future__ import annotations

import statistics
from dataclasses import asdict, dataclass
from datetime import date, timedelta

import duckdb

# Per-table configuration: which columns to watch.
TABLES: dict[str, dict] = {
    "orders": {
        "time": "order_ts",
        "key": "order_id",
        "null_cols": ["customer_id", "amount", "currency", "status", "source_system", "country"],
        "numeric": ["amount"],
        "dims": ["source_system", "currency", "status", "country"],
    },
    "payments": {
        "time": "paid_ts",
        "key": "payment_id",
        "null_cols": ["order_id", "method", "amount"],
        "numeric": ["amount"],
        "dims": ["method"],
    },
}


@dataclass
class Finding:
    check: str  # volume | null_rate | duplicates | mean_shift
    table: str
    column: str | None
    day: str  # worst anomalous day (ISO date)
    observed: float
    baseline: float  # median of the baseline window
    score: float  # robust z-score (signed)
    severity: str

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("observed", "baseline", "score"):
            d[k] = round(d[k], 4)
        return d

    def summary(self) -> str:
        col = f".{self.column}" if self.column else ""
        return (f"[{self.severity}] {self.check} on {self.table}{col} at {self.day}: "
                f"observed={self.observed:.4g} baseline={self.baseline:.4g} z={self.score:+.1f}")


def robust_z(history: list[float], x: float) -> float:
    """Robust z-score of x against history (median/MAD, with a variance floor)."""
    med = statistics.median(history)
    mad = statistics.median(abs(h - med) for h in history) * 1.4826
    floor = max(0.02 * abs(med), 1e-6)  # avoids infinite z on perfectly flat series
    return (x - med) / max(mad, floor)


def _series(con: duckdb.DuckDBPyConnection, sql: str, last_complete: date | None = None
            ) -> list[tuple[date, float]]:
    rows = [(d, float(v) if v is not None else 0.0) for d, v in con.execute(sql).fetchall()]
    return [r for r in rows if last_complete is None or r[0] <= last_complete]


def last_complete_day(con: duckdb.DuckDBPyConnection, table: str, time_col: str) -> date | None:
    """Newest day that is fully loaded: a trailing day whose latest row is before 22:00 is
    treated as still arriving, so it is not compared against full days (avoids false alarms)."""
    mx = con.execute(f"SELECT MAX({time_col}) FROM {table}").fetchone()[0]
    if mx is None:
        return None
    return mx.date() if mx.hour >= 22 else mx.date() - timedelta(days=1)


def _weekday_factors(base: list[tuple[date, float]]) -> dict[int, float]:
    """Per-weekday multiplier from the baseline (weekends often differ from weekdays)."""
    overall = statistics.median(v for _, v in base)
    if overall <= 0:
        return {}
    out = {}
    for wd in range(7):
        vals = [v for d, v in base if d.weekday() == wd]
        if len(vals) >= 2:
            out[wd] = max(statistics.median(vals) / overall, 0.1)
    return out


def _evaluate(series, recent_days, baseline_days, threshold, min_abs, min_rel=0.0,
              seasonal=False):
    """Return (day, observed, baseline_median, z) for the worst anomalous recent day."""
    if len(series) < recent_days + 7:
        return None
    base_pts = series[-(recent_days + baseline_days):-recent_days]
    fac = _weekday_factors(base_pts) if seasonal else {}
    adj = lambda d, v: v / fac.get(d.weekday(), 1.0)  # noqa: E731
    base = [adj(d, v) for d, v in base_pts]
    med = statistics.median(base)
    worst = None
    for day, v in series[-recent_days:]:
        va = adj(day, v)
        z = robust_z(base, va)
        if abs(z) >= threshold and abs(va - med) >= min_abs and abs(va - med) >= min_rel * abs(med):
            if worst is None or abs(z) > abs(worst[3]):
                worst = (day, v, med * fac.get(day.weekday(), 1.0), z)
    return worst


def _sev(z: float) -> str:
    z = abs(z)
    return "critical" if z >= 15 else "high" if z >= 8 else "medium"


def run_checks(
    con: duckdb.DuckDBPyConnection,
    recent_days: int = 3,
    baseline_days: int = 28,
    threshold: float = 5.0,
) -> list[Finding]:
    findings: list[Finding] = []
    for table, cfg in TABLES.items():
        t, key = cfg["time"], cfg["key"]
        day = f"CAST({t} AS DATE)"
        lcd = last_complete_day(con, table, t)

        def add(check, column, sql, min_abs, min_rel=0.0, table=table, lcd=lcd, seasonal=False):
            r = _evaluate(_series(con, sql, lcd), recent_days, baseline_days, threshold, min_abs,
                          min_rel, seasonal)
            if r:
                d, obs, med, z = r
                findings.append(Finding(check, table, column, d.isoformat(), obs, med, z, _sev(z)))

        add("volume", None,
            f"SELECT {day}, COUNT(*) FROM {table} GROUP BY 1 ORDER BY 1", min_abs=1, min_rel=0.15,
            seasonal=True)
        add("duplicates", key,
            f"SELECT {day}, COUNT(*) - COUNT(DISTINCT {key}) FROM {table} GROUP BY 1 ORDER BY 1",
            min_abs=3)
        for col in cfg["null_cols"]:
            add("null_rate", col,
                f"SELECT {day}, AVG(CASE WHEN {col} IS NULL THEN 1.0 ELSE 0.0 END) "
                f"FROM {table} GROUP BY 1 ORDER BY 1", min_abs=0.03)
        for col in cfg["numeric"]:
            add("mean_shift", col,
                f"SELECT {day}, AVG({col}) FROM {table} GROUP BY 1 ORDER BY 1",
                min_abs=0.0, min_rel=0.25)
    findings.sort(key=lambda f: -abs(f.score))
    return findings
