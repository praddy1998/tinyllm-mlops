import argparse
import json

import kserve
import torch

from tinyllm.model import load

MAX_NEW_TOKENS = 1000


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
        if isinstance(payload, bytes):  # KServe passes the raw body when Content-Type is not JSON
            payload = json.loads(payload)
        prompt = payload.get("prompt") or "\n"
        n = max(1, min(int(payload.get("max_new_tokens", 200)), MAX_NEW_TOKENS))
        temperature = max(0.05, float(payload.get("temperature", 0.8)))
        # Characters outside the training vocab are dropped.
        ids = [self.stoi[c] for c in prompt if c in self.stoi] or [self.stoi["\n"]]
        out = self.model.generate(torch.tensor([ids]), n, temperature)[0].tolist()
        return {"text": "".join(self.chars[i] for i in out[len(ids):])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(parents=[kserve.model_server.parser])
    parser.add_argument("--model_dir", default="/mnt/models")
    args, _ = parser.parse_known_args()
    kserve.ModelServer().start([TinyLLM(args.model_name, args.model_dir)])
