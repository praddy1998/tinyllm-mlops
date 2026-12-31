import json

import pytest

from tinyllm import registry as reg


@pytest.fixture
def model_dir(tmp_path):
    d = tmp_path / "model"
    d.mkdir()
    (d / "model.pt").write_bytes(b"weights")
    (d / "config.json").write_text(json.dumps({"d_model": 128, "n_layer": 4}))
    (d / "vocab.json").write_text(json.dumps(["a", "b"]))
    (d / "metrics.json").write_text(json.dumps({"val_loss": 1.71}))
    return d


@pytest.fixture
def store(tmp_path):
    return tmp_path / "registry"


def test_register_writes_model_and_card(store, model_dir, tmp_path):
    report = tmp_path / "eval.json"
    report.write_text(json.dumps({"metrics": {"word_validity": 0.76}, "failures": [], "cases": []}))
    card = reg.register(store, "abc123", model_dir, eval_report=report,
                        image="ecr/repo@sha256:feed", run_url="https://ci/run/1")
    v = store / "versions" / "abc123"
    assert (v / "model" / "model.pt").read_bytes() == b"weights"
    assert json.loads((v / "model_card.json").read_text()) == card
    assert card["metrics"] == {"val_loss": 1.71}
    assert card["behavioural_eval"]["metrics"] == {"word_validity": 0.76}
    assert card["lineage"]["dataset"]["sha256"] == reg.DATASET_SHA256
    assert card["lineage"]["config"]["n_layer"] == 4
    assert card["image"] == "ecr/repo@sha256:feed"


def test_versions_are_immutable(store, model_dir):
    reg.register(store, "v1", model_dir)
    with pytest.raises(reg.RegistryError, match="immutable"):
        reg.register(store, "v1", model_dir)


def test_register_needs_the_model_files(store, tmp_path):
    with pytest.raises(reg.RegistryError, match="missing"):
        reg.register(store, "v1", tmp_path)


def test_promote_moves_alias_and_keeps_history(store, model_dir):
    assert reg.resolve(store, "champion") is None
    reg.register(store, "v1", model_dir)
    reg.register(store, "v2", model_dir)
    reg.promote(store, "champion", "v1", "first")
    a = reg.promote(store, "champion", "v2", "passed all gates")
    assert reg.resolve(store, "champion") == "v2"
    assert [h["version"] for h in a["history"]] == ["v1"]
    # Promoting the current version again changes nothing.
    assert reg.promote(store, "champion", "v2")["history"] == a["history"]


def test_promote_refuses_unregistered_versions(store):
    with pytest.raises(reg.RegistryError, match="not registered"):
        reg.promote(store, "champion", "nope")


def test_rollback_restores_the_previous_champion(store, model_dir):
    for v in ("v1", "v2", "v3"):
        reg.register(store, v, model_dir)
        reg.promote(store, "champion", v)
    a = reg.rollback(store, "champion", "canary failed")
    assert a["version"] == "v2" and a["reason"] == "canary failed"
    assert [h["version"] for h in a["history"]] == ["v3", "v1"]
    assert reg.rollback(store, "champion")["version"] == "v3"


def test_rollback_without_history_fails(store, model_dir):
    reg.register(store, "v1", model_dir)
    reg.promote(store, "champion", "v1")
    with pytest.raises(reg.RegistryError, match="no earlier version"):
        reg.rollback(store, "champion")


def test_history_is_capped(store, model_dir):
    for i in range(reg.HISTORY_LIMIT + 5):
        reg.register(store, f"v{i}", model_dir)
        reg.promote(store, "champion", f"v{i}")
    assert len(reg.alias(store, "champion")["history"]) == reg.HISTORY_LIMIT


def test_cli_resolve_and_show(store, model_dir, capsys):
    reg.main(["register", "--store", str(store), "--version", "v1", "--model-dir", str(model_dir)])
    reg.main(["promote", "--store", str(store), "--version", "v1"])
    capsys.readouterr()
    reg.main(["resolve", "--store", str(store)])
    assert capsys.readouterr().out.strip() == "v1"
    reg.main(["show", "--store", str(store), "--version", "v1"])
    assert json.loads(capsys.readouterr().out)["version"] == "v1"
    with pytest.raises(SystemExit, match="not set"):
        reg.main(["resolve", "--store", str(store), "--alias", "staging"])
