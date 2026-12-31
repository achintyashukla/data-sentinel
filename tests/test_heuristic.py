import pytest

from datasentinel import heuristic
from datasentinel.checks import run_checks
from datasentinel.synth import SCENARIOS


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_heuristic_names_the_faulty_segment(make_db, name):
    con, sc = make_db(name, 1)
    report = heuristic.investigate(con, run_checks(con))
    assert sc.segment_value in report.text(), report.root_cause
    assert report.recommended_actions


def test_no_findings_report(make_db):
    con, _ = make_db(None, 1)
    assert heuristic.investigate(con, []).severity == "info"
