import pytest

from datasentinel.checks import robust_z, run_checks
from datasentinel.synth import SCENARIOS


def test_robust_z_ignores_outlier_in_history():
    history = [100, 101, 99, 100, 102, 98, 100, 5000]  # one spike must not blind the detector
    assert abs(robust_z(history, 100)) < 1
    assert robust_z(history, 200) > 10


def test_healthy_warehouse_has_no_findings(make_db):
    con, _ = make_db(None, 1)
    assert run_checks(con) == []


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_each_injected_fault_is_detected(make_db, name):
    con, sc = make_db(name, 1)
    findings = run_checks(con)
    assert any(f.check == sc.check and f.table == sc.table and
               (sc.column is None or f.column == sc.column) for f in findings), \
        [f.summary() for f in findings]


def test_partial_trailing_day_is_not_flagged(make_db):
    # payments spill into the next calendar day with only a few rows; that is not an incident
    con, _ = make_db(None, 1)
    assert not [f for f in run_checks(con) if f.table == "payments"]
