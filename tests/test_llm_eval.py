from tinyllm.llm_eval import gate, score

CORPUS = "ROMEO:\nBut soft, what light through yonder window breaks?\nIt is the east, and Juliet is the sun.\n"
VOCAB = {"but", "soft", "what", "light", "through", "yonder", "window", "breaks", "it", "is", "the", "east",
         "and", "juliet", "sun", "romeo"}
SUITE = {"max_regression": 0.05, "thresholds": {
    "word_validity": {"min": 0.8}, "repetition": {"max": 0.1}}}


def test_scores_real_text():
    m = score(["\nJULIET:\nIt is the sun and soft light.\n"], VOCAB, CORPUS, 1.0)
    assert m["word_validity"] == 1.0
    assert m["speaker_format"] == 1.0
    assert m["repetition"] == 0
    assert m["memorization"] == 0


def test_scores_gibberish_and_loops():
    m = score(["xq zzv qqk the the the the the the the the"], VOCAB, CORPUS, 0.0)
    assert m["word_validity"] < 0.8
    assert m["speaker_format"] == 0
    assert m["repetition"] >= 0.5
    assert m["deterministic"] == 0


def test_flags_regurgitated_training_text():
    m = score([CORPUS[:80]], VOCAB, CORPUS, 1.0)
    assert m["memorization"] == 1.0


def test_gate_thresholds():
    rows, failures = gate({"word_validity": 0.9, "repetition": 0.05}, SUITE)
    assert failures == [] and all("pass" in r for r in rows)
    _, failures = gate({"word_validity": 0.5, "repetition": 0.3}, SUITE)
    assert len(failures) == 2


def test_gate_regression_in_the_right_direction():
    base = {"word_validity": 0.95, "repetition": 0.0}
    # Both still meet their thresholds but each is worse than the baseline by more than 0.05.
    _, failures = gate({"word_validity": 0.85, "repetition": 0.08}, SUITE, base)
    assert [f.split()[0] for f in failures] == ["word_validity", "repetition"]
    # Better than the baseline is never a regression.
    _, failures = gate({"word_validity": 0.99, "repetition": 0.0}, SUITE, base)
    assert failures == []


def test_null_max_regression_keeps_only_the_absolute_limit():
    suite = {"max_regression": 0.05, "thresholds": {"speaker_format": {"min": 0.5, "max_regression": None}}}
    # A large drop against the baseline passes while the absolute floor holds...
    _, failures = gate({"speaker_format": 0.667}, suite, {"speaker_format": 0.958})
    assert failures == []
    # ...and the floor still fails.
    _, failures = gate({"speaker_format": 0.4}, suite, {"speaker_format": 0.958})
    assert [f.split()[0] for f in failures] == ["speaker_format"]
