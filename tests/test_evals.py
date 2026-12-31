from datasentinel.evals import run_eval, summarize


def test_heuristic_baseline_meets_the_bar():
    s = summarize(run_eval("heuristic", seeds=2))
    assert s["detection_rate"] >= 0.9 and s["localization_rate"] >= 0.9, s
