import argparse
import asyncio
import time

import kserve
import torch
from kserve.errors import InvalidInput
from prometheus_client import Counter, Gauge, Histogram

from tinyllm import guardrails, request
from tinyllm.model import load

# Requests inside predict right now, waiting or generating. KEDA scales the predictor on its sum across pods.
INFLIGHT = Gauge("tinyllm_inflight_requests", "Predict requests in progress")
# One count per guardrail finding, exported as tinyllm_guardrail_events_total.
GUARDRAIL_EVENTS = Counter("tinyllm_guardrail_events", "Guardrail findings", ["rail", "stage", "action"])
# Request outcomes and latency, which canary analysis compares between stable and canary pods:
# ok, invalid (400: bad or blocked input, the client's fault) and error (500: the model server's).
REQUESTS = Counter("tinyllm_requests", "Predict requests by outcome", ["code"])
LATENCY = Histogram("tinyllm_request_seconds", "Predict latency, including time queued",
                    buckets=(0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.75, 1, 1.5, 2, 3, 5, 8, 13, 20, 30))
# Series exist at 0 from startup, so increase() over a window counts a fresh pod's first requests.
for code in ("ok", "invalid", "error"):
    REQUESTS.labels(code)
GUARDRAIL_EVENTS.labels("degenerate_output", "output", "flag")


def count(findings):
    for f in findings:
        GUARDRAIL_EVENTS.labels(f.rail, f.stage, f.action).inc()


class TinyLLM(kserve.Model):
    def __init__(self, name, model_dir):
        super().__init__(name)
        self.model_dir = model_dir
        self.load()

    def load(self):
        self.model, self.chars = load(self.model_dir)
        self.stoi = {c: i for i, c in enumerate(self.chars)}
        self.ready = True
        return True

    async def predict(self, payload, headers=None, response_headers=None):
        start, code = time.perf_counter(), "error"
        try:
            with INFLIGHT.track_inprogress():
                out = await self._predict(payload)
            code = "ok"
            return out
        except InvalidInput:
            code = "invalid"
            raise
        finally:
            REQUESTS.labels(code).inc()
            LATENCY.observe(time.perf_counter() - start)

    async def _predict(self, payload):
        try:
            prompt, n, temperature, seed = request.parse(payload)
            prompt, found = guardrails.check_input(prompt)
        except guardrails.Blocked as e:
            count(e.findings)
            raise InvalidInput(str(e)) from None
        except ValueError as e:
            raise InvalidInput(str(e)) from None
        # The model only reads its last block_size tokens; characters outside the vocab are dropped.
        ids = [self.stoi[c] for c in prompt[-self.model.block_size:] if c in self.stoi] or [self.stoi["\n"]]
        # Generation is CPU-bound; a worker thread keeps the event loop free for health checks and /metrics.
        gen = torch.Generator().manual_seed(seed) if seed is not None else None
        out = (await asyncio.to_thread(self.model.generate, torch.tensor([ids]), n, temperature, gen))[0].tolist()
        text, out_found = guardrails.check_output("".join(self.chars[i] for i in out[len(ids):]))
        count(found + out_found)
        return {"text": text, "guardrails": guardrails.as_dicts(found + out_found)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(parents=[kserve.model_server.parser])
    parser.add_argument("--model_dir", default="/mnt/models")
    args, _ = parser.parse_known_args()
    kserve.ModelServer().start([TinyLLM(args.model_name, args.model_dir)])
