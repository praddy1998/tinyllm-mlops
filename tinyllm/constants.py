"""Pins shared by training and the registry; no heavy imports, so the registry runs without PyTorch."""

DATASET_URL = "https://raw.githubusercontent.com/karpathy/char-rnn/master/data/tinyshakespeare/input.txt"
# Pins the dataset: a changed upstream file would silently change every model and the baseline comparison.
DATASET_SHA256 = "86c4e6aa9db7c042ec79f339dcb96d42b0075e16b8fc2e86bf0ca57e2dc565ed"
