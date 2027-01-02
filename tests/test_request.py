import pytest

from tinyllm.request import MAX_PROMPT_CHARS, parse


def test_defaults():
    assert parse({}) == ("\n", 200, 0.8, None)


def test_raw_json_body():
    assert parse(b'{"prompt": "ROMEO:", "max_new_tokens": 5}') == ("ROMEO:", 5, 0.8, None)
    assert parse({"seed": 7})[3] == 7


@pytest.mark.parametrize("payload", [
    b"not json",
    [1, 2],
    {"prompt": 42},
    {"prompt": "x" * (MAX_PROMPT_CHARS + 1)},
    {"max_new_tokens": "abc"},
    {"max_new_tokens": 0},
    {"max_new_tokens": 1001},
    {"max_new_tokens": True},
    {"temperature": "hot"},
    {"temperature": 0},
    {"temperature": 99},
    {"seed": -1},
    {"seed": "7"},
    {"seed": True},
    {"seed": 1.5},
])
def test_rejects_invalid(payload):
    with pytest.raises(ValueError):
        parse(payload)
