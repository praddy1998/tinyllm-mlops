"""Eval gate: fails if validation loss is above a threshold or regresses against a baseline model."""
import argparse
import os
import sys
from pathlib import Path

import torch

from tinyllm.data import load_text, splits, val_loss
from tinyllm.model import load


def score(model_dir, text):
    model, chars = load(model_dir)
    _, val = splits(text, chars)
    return model, chars, val_loss(model, val, model.block_size, "cpu")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model-dir", default="artifacts/model")
    p.add_argument("--max-val-loss", type=float, default=2.0)
    p.add_argument("--baseline-dir", help="model to compare against, e.g. the last published one")
    p.add_argument("--max-regression", type=float, default=0.05, help="allowed val_loss increase over baseline")
    args = p.parse_args()

    text = load_text()
    model, chars, vl = score(args.model_dir, text)
    torch.manual_seed(0)
    sample = model.generate(torch.zeros((1, 1), dtype=torch.long), 200)[0].tolist()
    print("".join(chars[i] for i in sample))

    failures = []
    report = ["| check | value | limit | result |", "|---|---|---|---|"]
    ok = vl <= args.max_val_loss
    report.append(f"| val_loss | {vl:.3f} | {args.max_val_loss} | {'pass' if ok else 'FAIL'} |")
    if not ok:
        failures.append(f"val_loss {vl:.3f} > {args.max_val_loss}")

    if args.baseline_dir and (Path(args.baseline_dir) / "model.pt").exists():
        _, base_chars, base_vl = score(args.baseline_dir, text)
        if base_chars != chars:
            report.append("| vs baseline | vocab differs | | skipped |")
        else:
            delta = vl - base_vl
            ok = delta <= args.max_regression
            report.append(f"| vs baseline ({base_vl:.3f}) | {delta:+.3f} | +{args.max_regression} | {'pass' if ok else 'FAIL'} |")
            if not ok:
                failures.append(f"val_loss regressed by {delta:.3f} over baseline {base_vl:.3f}")
    else:
        report.append("| vs baseline | no baseline | | skipped |")

    print("\n".join(report))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("### Eval gate\n\n" + "\n".join(report) + "\n\n")
    if failures:
        sys.exit("FAIL: " + "; ".join(failures))
    print("PASS")


if __name__ == "__main__":
    main()
