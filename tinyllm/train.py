import argparse
import json
import time

import mlflow
import torch

from tinyllm.data import batch, load_text, splits, val_loss
from tinyllm.model import TinyGPT, save


def device():
    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--steps", type=int, default=2000)
    p.add_argument("--batch-size", type=int, default=32)
    p.add_argument("--block-size", type=int, default=128)
    p.add_argument("--d-model", type=int, default=128)
    p.add_argument("--n-layer", type=int, default=4)
    p.add_argument("--n-head", type=int, default=4)
    p.add_argument("--lr", type=float, default=3e-3)
    p.add_argument("--eval-every", type=int, default=250)
    p.add_argument("--out", default="artifacts/model")
    p.add_argument("--device", default=None, help="cpu, mps or cuda; auto-detected if unset")
    args = p.parse_args()

    torch.manual_seed(1337)
    dev = args.device or device()
    text = load_text()
    chars = sorted(set(text))
    train, val = splits(text, chars)
    model = TinyGPT(len(chars), args.block_size, args.d_model, args.n_head, args.n_layer).to(dev)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, args.steps)

    mlflow.set_experiment("tinyllm")
    with mlflow.start_run() as run:
        mlflow.log_params({**vars(args), "device": dev,
                           "params": sum(p.numel() for p in model.parameters())})
        start = time.time()
        for step in range(1, args.steps + 1):
            _, loss = model(*batch(train, args.block_size, args.batch_size, dev))
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            if step % args.eval_every == 0 or step == args.steps:
                vl = val_loss(model, val, args.block_size, dev)
                mlflow.log_metrics({"train_loss": loss.item(), "val_loss": vl}, step=step)
                print(f"step {step} train {loss.item():.3f} val {vl:.3f}", flush=True)

        metrics = {"val_loss": vl, "train_seconds": round(time.time() - start, 1), "run_id": run.info.run_id}
        save(model.cpu(), chars, args.out)
        with open(f"{args.out}/metrics.json", "w") as f:
            json.dump(metrics, f)
        mlflow.log_metric("train_seconds", metrics["train_seconds"])
        mlflow.log_artifacts(args.out, artifact_path="model")
        print(json.dumps(metrics))


if __name__ == "__main__":
    main()
