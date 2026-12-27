#!/usr/bin/env bash
# Runs the promptfoo live eval and guardrail red-team suite (evals/promptfooconfig.yaml) against the
# deployed predictor through a port-forward. Needs Node 22+; promptfoo is pinned and its telemetry is off.
set -euo pipefail
PROMPTFOO_VERSION="${PROMPTFOO_VERSION:-0.128.0}"
export PROMPTFOO_DISABLE_TELEMETRY=1 PROMPTFOO_DISABLE_UPDATE=1 PROMPTFOO_DISABLE_SHARING=1
# In a terminal promptfoo waits for input after the run; CI mode and a closed stdin keep it non-interactive.
export CI="${CI:-true}"

if [ -z "${TINYLLM_URL:-}" ]; then
  kubectl port-forward svc/tinyllm-predictor 8081:80 >/dev/null &
  PF=$!
  trap 'kill $PF' EXIT
  export TINYLLM_URL=http://localhost:8081/v1/models/tinyllm:predict
  for _ in $(seq 30); do curl -fs localhost:8081/v1/models/tinyllm >/dev/null && break; sleep 1; done
fi

status=0
npx -y "promptfoo@$PROMPTFOO_VERSION" eval -c evals/promptfooconfig.yaml --no-cache --no-progress-bar \
  --max-concurrency 2 -o promptfoo-results.json </dev/null || status=$?

if [ -n "${GITHUB_STEP_SUMMARY:-}" ] && [ -f promptfoo-results.json ]; then
  node -e '
    const r = require("./promptfoo-results.json").results;
    const rows = r.results.map(x => `| ${x.testCase.description} | ${x.success ? "pass" : "FAIL"} | ${x.latencyMs ?? ""} |`);
    console.log(`### Live eval and guardrail red team (promptfoo)\n\n${r.stats.successes} passed, ${r.stats.failures} failed\n\n| test | result | ms |\n|---|---|---|\n${rows.join("\n")}\n`);
  ' >> "$GITHUB_STEP_SUMMARY"
fi
exit $status
