import json
import math
from pathlib import Path

import pytest

from tinyllm import canary

POLICY = json.loads((Path(__file__).parents[1] / "k8s/canary/policy.json").read_text())


def side(requests=200, error_rate=0.0, p95=0.4, degenerate=0.0):
    return {"requests": requests, "error_rate": error_rate, "p95_seconds": p95, "degenerate_rate": degenerate}


def failed(rows):
    return [r[0] for r in rows if not r[4]]


def test_healthy_canary_is_promoted():
    promote, rows = canary.analyze(side(), side(p95=0.45), POLICY)
    assert promote and failed(rows) == []


@pytest.mark.parametrize("bad, check", [
    (side(p95=3.0), "p95 latency (s)"),
    (side(error_rate=0.05), "error rate"),
    (side(degenerate=0.2), "degenerate output rate"),
    (side(requests=5), "requests"),
])
def test_each_regression_rolls_back(bad, check):
    promote, rows = canary.analyze(side(), bad, POLICY)
    assert not promote and failed(rows) == [check]


def test_slack_absorbs_noise_on_fast_requests():
    # 50 ms vs 150 ms is 3x, but well inside the absolute slack.
    assert canary.analyze(side(p95=0.05), side(p95=0.15), POLICY)[0]


def test_too_little_stable_traffic_is_inconclusive():
    assert not canary.analyze(side(requests=3), side(), POLICY)[0]


def test_queries_select_each_side_by_pod_and_window():
    q = canary.queries(canary.PODS["canary"], 95)
    assert 'pod=~"tinyllm-canary-predictor-.*"' in q["requests"] and "[95s]" in q["p95_seconds"]
    assert 'code="error"' in q["errors"] and 'rail="degenerate_output"' in q["degenerate"]
    # The stable pattern must not also match canary pods.
    assert not canary.PODS["stable"].startswith("tinyllm-canary")


def test_collect_turns_counts_into_rates(monkeypatch):
    values = {"requests": 199.6, "errors": 2, "p95_seconds": float("nan"), "degenerate": 10}

    def fake(base, q):
        for name, query in canary.queries("x", 60).items():
            if q == query:
                return 0.0 if math.isnan(values[name]) else values[name]
        raise AssertionError(q)

    monkeypatch.setattr(canary, "PODS", {"stable": "x", "canary": "x"})
    monkeypatch.setattr(canary, "prom_query", fake)
    m = canary.collect("http://prom", 60)["canary"]
    assert m == {"requests": 200, "p95_seconds": 0.0, "error_rate": 0.01, "degenerate_rate": 0.05}


def test_report_states_the_decision():
    promote, rows = canary.analyze(side(), side(p95=3.0), POLICY)
    text = canary.report(rows, promote, 120)
    assert "ROLL BACK" in text and "| p95 latency (s) | 0.4 | 3 | 0.8 | FAIL |" in text
