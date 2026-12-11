import urllib.request
from pathlib import Path

import torch

URL = "https://raw.githubusercontent.com/karpathy/char-rnn/master/data/tinyshakespeare/input.txt"


def load_text(path="data/input.txt"):
    p = Path(path)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(URL, p)
    return p.read_text()


def splits(text, chars):
    """90/10 train/val split of the encoded text."""
    stoi = {c: i for i, c in enumerate(chars)}
    data = torch.tensor([stoi[c] for c in text], dtype=torch.long)
    n = int(0.9 * len(data))
    return data[:n], data[n:]


def batch(data, block_size, batch_size, device, generator=None):
    ix = torch.randint(len(data) - block_size - 1, (batch_size,), generator=generator)
    x = torch.stack([data[i:i + block_size] for i in ix])
    y = torch.stack([data[i + 1:i + block_size + 1] for i in ix])
    return x.to(device), y.to(device)


@torch.no_grad()
def val_loss(model, data, block_size, device, iters=50, batch_size=32):
    model.eval()
    g = torch.Generator().manual_seed(0)  # same val batches every call, global RNG untouched
    losses = [model(*batch(data, block_size, batch_size, device, g))[1].item() for _ in range(iters)]
    model.train()
    return sum(losses) / len(losses)
