import json

MAX_PROMPT_CHARS = 4096
MAX_NEW_TOKENS = 1000


def parse(payload):
    """Validates a predict request and returns (prompt, max_new_tokens, temperature, seed). Raises ValueError.

    seed is optional: with one, the same model and request always give the same text (evals, debugging).
    """
    if isinstance(payload, (bytes, str)):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as e:
            raise ValueError(f"body is not valid JSON: {e}") from None
    if not isinstance(payload, dict):
        raise ValueError("body must be a JSON object")

    prompt = payload.get("prompt", "\n")
    if not isinstance(prompt, str):
        raise ValueError("prompt must be a string")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(f"prompt is longer than {MAX_PROMPT_CHARS} characters")

    n = payload.get("max_new_tokens", 200)
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_NEW_TOKENS:
        raise ValueError(f"max_new_tokens must be an integer from 1 to {MAX_NEW_TOKENS}")

    t = payload.get("temperature", 0.8)
    if isinstance(t, bool) or not isinstance(t, (int, float)) or not 0.05 <= t <= 5:
        raise ValueError("temperature must be a number from 0.05 to 5")

    seed = payload.get("seed")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**63):
        raise ValueError("seed must be a non-negative integer")

    return prompt or "\n", n, float(t), seed
