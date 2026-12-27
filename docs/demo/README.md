# Demo

[tinyllm-demo.mp4](tinyllm-demo.mp4), 88 seconds, 1280x720. It is a recording of `scripts/demo.sh`, and every command in it ran for real:

1. Unit tests (37): model, KV cache, request validation, guardrails, eval harness
2. Behavioural eval of the trained model against `evals/suite.json`
3. The real KServe predictor: a normal answer, PII redacted, a credential blocked with a 400, prompt injection flagged, and the guardrail counters in `/metrics`
4. The promptfoo live eval and red team against that endpoint: 10 of 10 pass
5. From the GitHub Actions run for PR #13: the in-cluster load test (3,600 requests, 0 errors, p95 375 ms) and KEDA scaling the predictor to 3 replicas

The AWS key in the video is a dummy value, used to show the block.

`tinyllm-demo.cast` is the raw terminal recording. `asciinema play docs/demo/tinyllm-demo.cast` replays it in a terminal.

## Record it again

Needs a trained model in `artifacts/model` (`make train`), Node 22+, asciinema 2, Playwright with Chromium, and ffmpeg. `gh` signed in adds step 5.

```bash
asciinema rec --cols 118 --rows 34 -i 1.5 -c scripts/demo.sh docs/demo/tinyllm-demo.cast
cd docs/demo/render && npm i asciinema-player@3 playwright && node rec.js   # writes video/*.webm
ffmpeg -ss 1 -i video/*.webm -c:v libx264 -crf 26 -pix_fmt yuv420p -r 25 -movflags +faststart ../tinyllm-demo.mp4
```
