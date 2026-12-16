import argparse
import asyncio

import kserve
import torch
from kserve.errors import InvalidInput
from prometheus_client import Gauge

from tinyllm import request
from tinyllm.model import load

# Requests inside predict right now, waiting or generating. KEDA scales the predictor on its sum across pods.
INFLIGHT = Gauge("tinyllm_inflight_requests", "Predict requests in progress")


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
        with INFLIGHT.track_inprogress():
            return await self._predict(payload)

    async def _predict(self, payload):
        try:
            prompt, n, temperature = request.parse(payload)
        except ValueError as e:
            raise InvalidInput(str(e)) from None
        # The model only reads its last block_size tokens; characters outside the vocab are dropped.
        ids = [self.stoi[c] for c in prompt[-self.model.block_size:] if c in self.stoi] or [self.stoi["\n"]]
        # Generation is CPU-bound; a worker thread keeps the event loop free for health checks and /metrics.
        out = (await asyncio.to_thread(self.model.generate, torch.tensor([ids]), n, temperature))[0].tolist()
        return {"text": "".join(self.chars[i] for i in out[len(ids):])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(parents=[kserve.model_server.parser])
    parser.add_argument("--model_dir", default="/mnt/models")
    args, _ = parser.parse_known_args()
    kserve.ModelServer().start([TinyLLM(args.model_name, args.model_dir)])
