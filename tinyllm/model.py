import json
from pathlib import Path

import torch
import torch.nn as nn
import torch.nn.functional as F


class TinyGPT(nn.Module):
    """Character-level decoder-only transformer."""

    def __init__(self, vocab_size, block_size=128, d_model=128, n_head=4, n_layer=4, dropout=0.1):
        super().__init__()
        self.config = dict(vocab_size=vocab_size, block_size=block_size, d_model=d_model,
                           n_head=n_head, n_layer=n_layer, dropout=dropout)
        self.block_size = block_size
        self.tok = nn.Embedding(vocab_size, d_model)
        self.pos = nn.Embedding(block_size, d_model)
        layer = nn.TransformerEncoderLayer(d_model, n_head, 4 * d_model, dropout,
                                           batch_first=True, norm_first=True)
        self.blocks = nn.TransformerEncoder(layer, n_layer, enable_nested_tensor=False)
        self.ln = nn.LayerNorm(d_model)
        self.head = nn.Linear(d_model, vocab_size, bias=False)

    def forward(self, idx, targets=None):
        t = idx.size(1)
        x = self.tok(idx) + self.pos(torch.arange(t, device=idx.device))
        mask = nn.Transformer.generate_square_subsequent_mask(t, device=idx.device)
        logits = self.head(self.ln(self.blocks(x, mask=mask, is_causal=True)))
        if targets is None:
            return logits, None
        return logits, F.cross_entropy(logits.view(-1, logits.size(-1)), targets.view(-1))

    @torch.no_grad()
    def generate(self, idx, max_new_tokens, temperature=1.0):
        for _ in range(max_new_tokens):
            logits, _ = self(idx[:, -self.block_size:])
            probs = F.softmax(logits[:, -1] / temperature, dim=-1)
            idx = torch.cat([idx, torch.multinomial(probs, 1)], dim=1)
        return idx


def save(model, chars, out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    torch.save(model.state_dict(), out / "model.pt")
    (out / "config.json").write_text(json.dumps(model.config))
    (out / "vocab.json").write_text(json.dumps(chars))


def load(model_dir, device="cpu"):
    """Returns (model, chars) from a directory written by save()."""
    d = Path(model_dir)
    chars = json.loads((d / "vocab.json").read_text())
    model = TinyGPT(**json.loads((d / "config.json").read_text()))
    model.load_state_dict(torch.load(d / "model.pt", map_location=device, weights_only=True))
    return model.to(device).eval(), chars
