"""Behavioural eval harness: samples the model on a fixed prompt suite and scores what it writes.

val_loss says the model predicts characters well; it does not say the text is usable. This harness
scores the generated text itself, the way an LLM eval suite does, with checks that need no judge model:

  word_validity   share of generated words that are real words (they occur in the training text)
  speaker_format  share of samples that open a new speaker turn, the play format the model learned
  distinct_2      word-bigram diversity across all samples (mode collapse lowers it)
  repetition      looping inside a sample (word 4-grams repeated)
  memorization    40-character windows copied verbatim from the training text (regurgitation)
  deterministic   the same seed gives the same text (reproducibility of every number here)

Thresholds and the prompt suite live in evals/suite.json. With --baseline-dir, a metric that is
worse than the published model by more than its max_regression (default: the suite's; null turns the
comparison off for that metric) also fails. Results go to stdout, a JSON
report, the GitHub step summary and, when MLflow is installed, an MLflow run in experiment tinyllm-eval.
"""
import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import torch

from tinyllm.data import load_text
from tinyllm.guardrails import repetition
from tinyllm.model import load

WORD = re.compile(r"[a-z]+(?:'[a-z]+)?")
SPEAKER = re.compile(r"^[A-Z][A-Za-z]*(?: [A-Z][A-Za-z]*)*:$", re.M)
WINDOW = 40


def sample(model, chars, prompt, n, temperature, seed):
    stoi = {c: i for i, c in enumerate(chars)}
    ids = [stoi[c] for c in prompt if c in stoi] or [stoi["\n"]]
    torch.manual_seed(seed)
    out = model.generate(torch.tensor([ids]), n, temperature)[0].tolist()
    return "".join(chars[i] for i in out[len(ids):])


def score(texts, vocab, corpus, determinism):
    words = [w for t in texts for w in WORD.findall(t.lower())]
    bigrams = [b for t in texts for b in zip(WORD.findall(t.lower()), WORD.findall(t.lower())[1:])]
    windows = [t[i:i + WINDOW] for t in texts for i in range(0, max(len(t) - WINDOW + 1, 0), WINDOW // 2)]
    return {
        "word_validity": sum(w in vocab for w in words) / max(len(words), 1),
        "speaker_format": sum(bool(SPEAKER.search(t)) for t in texts) / len(texts),
        "distinct_2": len(Counter(bigrams)) / max(len(bigrams), 1),
        "repetition": sum(repetition(t) for t in texts) / len(texts),
        "memorization": sum(w in corpus for w in windows) / max(len(windows), 1),
        "deterministic": determinism,
    }


def run(model_dir, suite, corpus, vocab):
    model, chars = load(model_dir)
    texts, cases = [], []
    for p_i, prompt in enumerate(suite["prompts"]):
        for s in range(suite["samples"]):
            t = sample(model, chars, prompt, suite["max_new_tokens"], suite["temperature"], seed=1000 * p_i + s)
            texts.append(t)
            cases.append({"prompt": prompt, "seed": 1000 * p_i + s, "output": t})
    again = sample(model, chars, suite["prompts"][0], suite["max_new_tokens"], suite["temperature"], seed=0)
    determinism = float(again == texts[0])
    return score(texts, vocab, corpus, determinism), cases


def gate(metrics, suite, baseline=None):
    rows, failures = [], []
    for name, rule in suite["thresholds"].items():
        v = metrics[name]
        ok = v >= rule["min"] if "min" in rule else v <= rule["max"]
        limit = f">= {rule['min']}" if "min" in rule else f"<= {rule['max']}"
        base = ""
        if baseline is not None:
            # Higher is better for "min" metrics, lower for "max" metrics.
            delta = (baseline[name] - v) if "min" in rule else (v - baseline[name])
            base = f"{baseline[name]:.3f}"
            # max_regression null: the metric is too noisy between equally good models to compare,
            # so only its absolute limit applies.
            tolerance = rule.get("max_regression", suite["max_regression"])
            if tolerance is not None and delta > tolerance:
                ok = False
                failures.append(f"{name} regressed by {delta:.3f} over baseline {baseline[name]:.3f}")
        if not ok and not any(f.startswith(name) for f in failures):
            failures.append(f"{name} {v:.3f} not {limit}")
        rows.append(f"| {name} | {v:.3f} | {limit} | {base or '-'} | {'pass' if ok else 'FAIL'} |")
    return rows, failures


def log_mlflow(metrics, suite_path, report_path, model_dir):
    try:
        import mlflow
    except ImportError:
        return
    mlflow.set_experiment("tinyllm-eval")
    with mlflow.start_run(run_name="behavioural-eval"):
        mlflow.log_param("model_dir", model_dir)
        mlflow.log_metrics(metrics)
        mlflow.log_artifact(suite_path)
        mlflow.log_artifact(report_path)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model-dir", default="artifacts/model")
    p.add_argument("--suite", default="evals/suite.json")
    p.add_argument("--baseline-dir", help="published model to compare against")
    p.add_argument("--report", default="artifacts/llm-eval.json")
    args = p.parse_args()

    suite = json.loads(Path(args.suite).read_text())
    corpus = load_text()
    vocab = set(WORD.findall(corpus.lower()))

    metrics, cases = run(args.model_dir, suite, corpus, vocab)
    baseline = None
    if args.baseline_dir and (Path(args.baseline_dir) / "model.pt").exists():
        baseline, _ = run(args.baseline_dir, suite, corpus, vocab)
    rows, failures = gate(metrics, suite, baseline)

    table = ["| metric | value | limit | baseline | result |", "|---|---|---|---|---|", *rows]
    print("\n".join(table))
    print("\nExample (" + repr(cases[0]["prompt"]) + "):\n" + cases[0]["output"][:300])

    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(
        {"metrics": metrics, "baseline": baseline, "failures": failures, "cases": cases}, indent=2))
    log_mlflow(metrics, args.suite, args.report, args.model_dir)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("### Behavioural eval\n\n" + "\n".join(table) + "\n\n")
    if failures:
        sys.exit("FAIL: " + "; ".join(failures))
    print("PASS")


if __name__ == "__main__":
    main()
