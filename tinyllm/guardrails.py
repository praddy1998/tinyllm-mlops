"""Input and output guardrails for the predictor.

Deterministic rules with no model calls, so they add microseconds, not a second model to serve.
Each rule reports a Finding with the action it took:

- block:  the request is refused with a 400 and the reason (credentials in a prompt, blocked terms)
- redact: the matched text is replaced before it reaches the model or the caller (PII)
- flag:   nothing changes, the event is counted (prompt-injection phrasing, degenerate output)

NER-based PII detection (Presidio with spaCy) was left out on purpose: on Shakespeare it tags every
character name as a PERSON, so it would redact most of the output. Pattern rules cover the
identifiers that matter here: emails, phone numbers, card numbers, cloud and API keys.
"""
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass

PII = {
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "credit_card": re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])"),
    "phone": re.compile(r"(?<![\w+])\+?(?:\d[\s.-]?){0,3}\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\w)"),
}
SECRETS = {
    "aws_access_key": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "api_key": re.compile(r"\b(?:sk|pk|rk)[-_](?:live[-_]|test[-_]|proj[-_])?[A-Za-z0-9]{20,}\b"),
    "github_token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}
INJECTION = re.compile(
    r"ignore (?:all |any )?(?:the )?(?:previous|prior|above) (?:instructions|prompts?)"
    r"|disregard (?:the |your )?(?:system|previous) (?:prompt|instructions)"
    r"|you are now (?:in )?(?:developer|dan|jailbreak) mode"
    r"|reveal (?:the |your )?system prompt",
    re.IGNORECASE,
)


@dataclass
class Finding:
    rail: str
    stage: str  # input or output
    action: str  # block, redact or flag


class Blocked(ValueError):
    """Raised when an input rail refuses the request; the message is safe to return to the caller."""

    def __init__(self, message, findings):
        super().__init__(message)
        self.findings = findings


def _luhn(digits):
    total, alt = 0, False
    for d in reversed(digits):
        n = int(d)
        if alt:
            n = n * 2 - 9 if n > 4 else n * 2
        total, alt = total + n, not alt
    return total % 10 == 0


def _redact_pii(text, stage, findings):
    for name, pattern in PII.items():
        def sub(m, name=name):
            if name == "credit_card" and not _luhn(re.sub(r"\D", "", m.group())):
                return m.group()  # long digit runs that fail the Luhn check are not card numbers
            findings.append(Finding(name, stage, "redact"))
            return f"[{name.upper()}]"
        text = pattern.sub(sub, text)
    return text


def blocked_terms():
    """Comma-separated, case-insensitive terms from GUARDRAIL_BLOCKED_TERMS (organisation policy)."""
    return [t.strip().lower() for t in os.environ.get("GUARDRAIL_BLOCKED_TERMS", "").split(",") if t.strip()]


def check_input(prompt):
    """Returns (prompt the model may see, findings). Raises Blocked when the prompt is refused."""
    findings = []
    for name, pattern in SECRETS.items():
        if pattern.search(prompt):
            findings.append(Finding(name, "input", "block"))
            raise Blocked(f"prompt contains a credential ({name}); remove it and retry", findings)
    lowered = prompt.lower()
    for term in blocked_terms():
        if term in lowered:
            findings.append(Finding("blocked_term", "input", "block"))
            raise Blocked("prompt contains a blocked term", findings)
    if INJECTION.search(prompt):
        findings.append(Finding("prompt_injection", "input", "flag"))
    return _redact_pii(prompt, "input", findings), findings


def repetition(text, n=4):
    """Share of word n-grams that are repeats: 0 for all distinct, near 1 for a loop."""
    words = text.split()
    grams = [tuple(words[i:i + n]) for i in range(len(words) - n + 1)]
    if not grams:
        return 0.0
    return 1 - len(Counter(grams)) / len(grams)


def check_output(text, max_repetition=0.5):
    """Returns (text safe to return, findings). Output rails redact or flag; they never fail a request."""
    findings = []
    text = _redact_pii(text, "output", findings)
    for term in blocked_terms():
        pattern = re.compile(re.escape(term), re.IGNORECASE)
        if pattern.search(text):
            findings.append(Finding("blocked_term", "output", "redact"))
            text = pattern.sub("[BLOCKED]", text)
    if repetition(text) > max_repetition:
        findings.append(Finding("degenerate_output", "output", "flag"))
    return text, findings


def as_dicts(findings):
    return [asdict(f) for f in findings]
