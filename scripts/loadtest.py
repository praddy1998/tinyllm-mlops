"""Load-test gate: fires concurrent predict requests and fails if any error or p95 latency is over the limit."""
import argparse
import json
import os
import statistics
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor


def call(url, body):
    start = time.perf_counter()
    try:
        req = urllib.request.Request(url, body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            ok = r.status == 200 and "text" in json.load(r)
    except Exception:
        ok = False
    return time.perf_counter() - start, ok


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://localhost:8080/v1/models/tinyllm:predict")
    p.add_argument("--requests", type=int, default=200)
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("--max-new-tokens", type=int, default=50)
    p.add_argument("--max-p95-ms", type=float, default=1500)
    args = p.parse_args()

    body = json.dumps({"prompt": "ROMEO:", "max_new_tokens": args.max_new_tokens}).encode()
    start = time.perf_counter()
    with ThreadPoolExecutor(args.concurrency) as pool:
        results = list(pool.map(lambda _: call(args.url, body), range(args.requests)))
    wall = time.perf_counter() - start

    lat = sorted(r[0] * 1000 for r in results)
    errors = sum(not r[1] for r in results)
    p50 = statistics.median(lat)
    p95 = lat[int(0.95 * (len(lat) - 1))]
    report = (f"| requests | concurrency | errors | p50 ms | p95 ms | req/s |\n|---|---|---|---|---|---|\n"
              f"| {args.requests} | {args.concurrency} | {errors} | {p50:.0f} | {p95:.0f} | {args.requests / wall:.1f} |\n")
    print(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("### Load test\n\n" + report)

    if errors or p95 > args.max_p95_ms:
        sys.exit(f"FAIL: errors={errors}, p95={p95:.0f}ms (limit {args.max_p95_ms:.0f}ms)")
    print("PASS")


if __name__ == "__main__":
    main()
