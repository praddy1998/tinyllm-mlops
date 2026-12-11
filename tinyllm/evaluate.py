"""Eval gate: exits non-zero if the model's validation loss is above the threshold."""
import argparse
import sys

import torch

from tinyllm.data import load_text, splits, val_loss
from tinyllm.model import load


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model-dir", default="artifacts/model")
    p.add_argument("--max-val-loss", type=float, default=2.0)
    args = p.parse_args()

    model, chars = load(args.model_dir)
    _, val = splits(load_text(), chars)
    vl = val_loss(model, val, model.block_size, "cpu")
    torch.manual_seed(0)
    sample = model.generate(torch.zeros((1, 1), dtype=torch.long), 200)[0].tolist()
    print("".join(chars[i] for i in sample))
    print(f"val_loss={vl:.3f} threshold={args.max_val_loss}")
    if vl > args.max_val_loss:
        sys.exit(f"FAIL: val_loss {vl:.3f} > {args.max_val_loss}")
    print("PASS")


if __name__ == "__main__":
    main()
