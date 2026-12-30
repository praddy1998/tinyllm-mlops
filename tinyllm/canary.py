"""Canary analysis: compares the canary's live metrics with stable's over the same window.

Both serve the same traffic mix at once (an HTTPRoute splits it by weight), so a difference
is the new model or image, not the time of day. Checks, from k8s/canary/policy.json:

- enough requests on both sides, or the result is inconclusive and counts as a failure
- 5xx error rate no more than max_error_rate_increase above stable's
- p95 latency no more than max_p95_ratio x stable's, plus p95_slack_seconds
- degenerate-output guardrail rate (an online model-quality signal) no more than
  max_degenerate_rate_increase above stable's

Latency is end to end, queueing included, which is what users feel. Stable carries most of the
traffic, so under load its queue is longer: the comparison favours the canary, and the ratio and
slack only catch a canary that is clearly slower, not one a few percent slower.

    python -m tinyllm.canary --prometheus http://localhost:9090 --since <unix time traffic started>

Exits 0 to promote, 1 to roll back. Standard library only.
"""
import argparse
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request

PODS = {"stable": "tinyllm-predictor-.*", "canary": "tinyllm-canary-predictor-.*"}


def queries(pods, window):
    sel = f'namespace="default", pod=~"{pods}"'
    return {
        "requests": f"sum(increase(tinyllm_requests_total{{{sel}}}[{window}s]))",
        "errors": f'sum(increase(tinyllm_requests_total{{{sel}, code="error"}}[{window}s]))',
        "p95_seconds": f"histogram_quantile(0.95, sum by (le) (increase(tinyllm_request_seconds_bucket{{{sel}}}[{window}s])))",
        "degenerate": f'sum(increase(tinyllm_guardrail_events_total{{{sel}, rail="degenerate_output"}}[{window}s]))',
    }


def prom_query(base, q):
    url = f"{base}/api/v1/query?" + urllib.parse.urlencode({"query": q})
    with urllib.request.urlopen(url, timeout=15) as r:
        result = json.load(r)["data"]["result"]
    value = float(result[0]["value"][1]) if result else 0.0
    return 0.0 if math.isnan(value) else value


def collect(base, window):
    out = {}
    for side, pods in PODS.items():
        m = {k: prom_query(base, q) for k, q in queries(pods, window).items()}
        n = round(m["requests"])  # increase() extrapolates to the window edges, so it is rarely whole
        out[side] = {"requests": n, "p95_seconds": m["p95_seconds"],
                     "error_rate": m["errors"] / n if n else 0.0,
                     "degenerate_rate": m["degenerate"] / n if n else 0.0}
    return out


def analyze(stable, canary, policy):
    """Returns (promote, rows); each row is (check, stable, canary, limit, passed)."""
    p95_limit = stable["p95_seconds"] * policy["max_p95_ratio"] + policy["p95_slack_seconds"]
    rows = [
        ("requests", stable["requests"], canary["requests"], f">= {policy['min_requests']} each",
         min(stable["requests"], canary["requests"]) >= policy["min_requests"]),
        ("error rate", stable["error_rate"], canary["error_rate"],
         stable["error_rate"] + policy["max_error_rate_increase"],
         canary["error_rate"] <= stable["error_rate"] + policy["max_error_rate_increase"]),
        ("p95 latency (s)", stable["p95_seconds"], canary["p95_seconds"], p95_limit,
         canary["p95_seconds"] <= p95_limit),
        ("degenerate output rate", stable["degenerate_rate"], canary["degenerate_rate"],
         stable["degenerate_rate"] + policy["max_degenerate_rate_increase"],
         canary["degenerate_rate"] <= stable["degenerate_rate"] + policy["max_degenerate_rate_increase"]),
    ]
    return all(r[4] for r in rows), rows


def fmt(v):
    return v if isinstance(v, str) else f"{v:.3f}".rstrip("0").rstrip(".") if v % 1 else f"{v:.0f}"


def report(rows, promote, window):
    lines = [f"Canary analysis over the last {window}s: **{'PROMOTE' if promote else 'ROLL BACK'}**", "",
             "| check | stable | canary | limit | result |", "|---|---|---|---|---|"]
    lines += [f"| {c} | {fmt(s)} | {fmt(k)} | {fmt(lim)} | {'pass' if ok else 'FAIL'} |" for c, s, k, lim, ok in rows]
    return "\n".join(lines) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m tinyllm.canary")
    p.add_argument("--prometheus", default="http://localhost:9090")
    p.add_argument("--since", type=float, required=True, help="unix time the split traffic started")
    p.add_argument("--policy", default="k8s/canary/policy.json")
    p.add_argument("--title", default="Canary analysis")
    args = p.parse_args(argv)

    with open(args.policy) as f:
        policy = json.load(f)
    window = max(30, math.ceil(time.time() - args.since))
    metrics = collect(args.prometheus, window)
    promote, rows = analyze(metrics["stable"], metrics["canary"], policy)
    text = report(rows, promote, window)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(f"### {args.title}\n\n{text}\n")
    sys.exit(0 if promote else 1)


if __name__ == "__main__":
    main()
