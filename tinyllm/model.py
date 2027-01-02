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
    def generate(self, idx, max_new_tokens, temperature=1.0, generator=None):
        """Samples tokens with a key/value cache, so each new token costs one position instead of the whole context.

        Pass a seeded torch.Generator for reproducible output, independent of other requests and threads.

        When the cache reaches block_size it is rebuilt from the last block_size // 2 tokens, because positions
        are absolute and cannot slide. Inference only: dropout is not applied.
        """
        cache = None
        for _ in range(max_new_tokens):
            if cache is None or cache[0][0].size(2) >= self.block_size:
                keep = self.block_size if cache is None else self.block_size // 2
                logits, cache = self._forward_cached(idx[:, -keep:], None)
            else:
                logits, cache = self._forward_cached(idx[:, -1:], cache)
            probs = F.softmax(logits / temperature, dim=-1)
            idx = torch.cat([idx, torch.multinomial(probs, 1, generator=generator)], dim=1)
        return idx

    def _forward_cached(self, idx, cache):
        """Runs the encoder layers by hand on new tokens, attending to cached keys and values.

        Uses the nn.TransformerEncoderLayer weights as they are (pre-norm, ReLU), so saved models load unchanged.
        Returns the logits of the last position and the updated cache: one (keys, values) pair per layer.
        """
        b, t = idx.shape
        past = 0 if cache is None else cache[0][0].size(2)
        assert t == 1 or past == 0, "prefill a whole context, or extend a cache one token at a time"
        x = self.tok(idx) + self.pos(torch.arange(past, past + t, device=idx.device))
        new_cache = []
        for i, layer in enumerate(self.blocks.layers):
            attn = layer.self_attn
            h = attn.num_heads
            q, k, v = F.linear(layer.norm1(x), attn.in_proj_weight, attn.in_proj_bias).chunk(3, dim=-1)
            q, k, v = (z.view(b, t, h, -1).transpose(1, 2) for z in (q, k, v))
            if cache is not None:
                k = torch.cat([cache[i][0], k], dim=2)
                v = torch.cat([cache[i][1], v], dim=2)
            new_cache.append((k, v))
            y = F.scaled_dot_product_attention(q, k, v, is_causal=t > 1)
            x = x + attn.out_proj(y.transpose(1, 2).reshape(b, t, -1))
            x = x + layer.linear2(layer.activation(layer.linear1(layer.norm2(x))))
        return self.head(self.ln(x[:, -1])), new_cache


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
