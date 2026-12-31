"""Model registry: immutable versions with a model card, and movable aliases such as `champion`.

Layout (a local directory; CI mirrors it to s3://<bucket>/registry/ with `aws s3`):

    versions/<version>/model/            model.pt, config.json, vocab.json, metrics.json
    versions/<version>/model_card.json   lineage and evidence: commit, dataset, metrics, evals, image
    aliases/<alias>.json                 {"version": ..., "history": [older versions, newest first]}

A version is never rewritten. Promotion and rollback only move an alias, so they are instant and
the previous model is always one command away. The MLflow Model Registry has the same model
(versions plus aliases) but needs a persistent tracking server; this needs only the bucket.

    python -m tinyllm.registry register --store DIR --version SHA --model-dir artifacts/model \
        [--eval-report artifacts/llm-eval.json] [--image REF@sha256:...] [--run-url URL]
    python -m tinyllm.registry promote  --store DIR --alias champion --version SHA [--reason TEXT]
    python -m tinyllm.registry rollback --store DIR --alias champion [--reason TEXT]
    python -m tinyllm.registry resolve  --store DIR --alias champion
    python -m tinyllm.registry show     --store DIR --version SHA
"""
import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from tinyllm.constants import DATASET_SHA256

MODEL_FILES = ("model.pt", "config.json", "vocab.json", "metrics.json")
HISTORY_LIMIT = 20


class RegistryError(RuntimeError):
    pass


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read(path):
    return json.loads(Path(path).read_text())


def _write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def model_card(model_dir, version, eval_report=None, image=None, run_url=None):
    model_dir = Path(model_dir)
    card = {
        "version": version,
        "registered_at": _now(),
        "lineage": {
            "git_commit": version,
            "dataset": {"name": "tiny-shakespeare", "sha256": DATASET_SHA256},
            "config": _read(model_dir / "config.json"),
            "run_url": run_url,
        },
        "metrics": _read(model_dir / "metrics.json") if (model_dir / "metrics.json").exists() else {},
        "image": image,
    }
    if eval_report:
        report = _read(eval_report)
        card["behavioural_eval"] = {"metrics": report["metrics"], "failures": report["failures"]}
    return card


def register(store, version, model_dir, eval_report=None, image=None, run_url=None):
    """Copies the model in as a new immutable version with its card. Re-registering a version fails."""
    dest = Path(store) / "versions" / version
    if dest.exists():
        raise RegistryError(f"version {version} is already registered; versions are immutable")
    missing = [f for f in MODEL_FILES[:3] if not (Path(model_dir) / f).exists()]
    if missing:
        raise RegistryError(f"{model_dir} is missing {', '.join(missing)}")
    card = model_card(model_dir, version, eval_report, image, run_url)
    (dest / "model").mkdir(parents=True)
    for name in MODEL_FILES:
        if (Path(model_dir) / name).exists():
            shutil.copy2(Path(model_dir) / name, dest / "model" / name)
    _write(dest / "model_card.json", card)
    return card


def alias(store, name):
    path = Path(store) / "aliases" / f"{name}.json"
    return _read(path) if path.exists() else None


def resolve(store, name):
    a = alias(store, name)
    return a["version"] if a else None


def promote(store, name, version, reason=""):
    """Points the alias at a version. The version's card must be in the store, or this fails.

    Only the alias file is needed to promote (CI downloads just that and the new version's card),
    so this checks the card and does not require the whole registry locally.
    """
    if not (Path(store) / "versions" / version / "model_card.json").exists():
        raise RegistryError(f"version {version} is not registered")
    current = alias(store, name) or {"version": None, "history": []}
    if current["version"] == version:
        return current
    history = current["history"]
    if current["version"]:
        history = [{"version": current["version"], "since": current.get("updated_at"),
                    "replaced_at": _now(), "reason": reason}] + history
    updated = {"alias": name, "version": version, "updated_at": _now(), "reason": reason,
               "history": history[:HISTORY_LIMIT]}
    _write(Path(store) / "aliases" / f"{name}.json", updated)
    return updated


def rollback(store, name, reason="rollback"):
    """Points the alias back at the version it replaced last."""
    current = alias(store, name)
    if not current or not current["history"]:
        raise RegistryError(f"alias {name} has no earlier version to roll back to")
    previous, *rest = current["history"]
    updated = {"alias": name, "version": previous["version"], "updated_at": _now(), "reason": reason,
               "history": [{"version": current["version"], "since": current.get("updated_at"),
                            "replaced_at": _now(), "reason": reason}] + rest}
    _write(Path(store) / "aliases" / f"{name}.json", updated)
    return updated


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m tinyllm.registry")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("register")
    r.add_argument("--version", required=True)
    r.add_argument("--model-dir", default="artifacts/model")
    r.add_argument("--eval-report")
    r.add_argument("--image")
    r.add_argument("--run-url")
    for name in ("promote", "rollback", "resolve"):
        s = sub.add_parser(name)
        s.add_argument("--alias", default="champion")
        if name == "promote":
            s.add_argument("--version", required=True)
        if name != "resolve":
            s.add_argument("--reason", default="")
    sh = sub.add_parser("show")
    sh.add_argument("--version", required=True)
    for s in sub.choices.values():
        s.add_argument("--store", default="artifacts/registry")
    args = p.parse_args(argv)

    try:
        if args.cmd == "register":
            out = register(args.store, args.version, args.model_dir, args.eval_report, args.image, args.run_url)
        elif args.cmd == "promote":
            out = promote(args.store, args.alias, args.version, args.reason)
        elif args.cmd == "rollback":
            out = rollback(args.store, args.alias, args.reason or "rollback")
        elif args.cmd == "resolve":
            version = resolve(args.store, args.alias)
            if not version:
                sys.exit(f"alias {args.alias} is not set")
            print(version)
            return
        else:
            out = _read(Path(args.store) / "versions" / args.version / "model_card.json")
    except RegistryError as e:
        sys.exit(f"registry: {e}")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
