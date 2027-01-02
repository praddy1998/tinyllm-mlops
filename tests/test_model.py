import torch

from tinyllm.model import TinyGPT, load, save


def tiny():
    return TinyGPT(vocab_size=10, block_size=8, d_model=16, n_head=2, n_layer=1)


def test_forward_shapes_and_loss():
    x = torch.randint(10, (2, 8))
    logits, loss = tiny()(x, x)
    assert logits.shape == (2, 8, 10)
    assert loss.item() > 0


def test_causal_mask_hides_future_tokens():
    m = tiny().eval()
    a = torch.tensor([[1, 2, 3, 4]])
    b = torch.tensor([[1, 2, 3, 9]])
    la, _ = m(a)
    lb, _ = m(b)
    assert torch.allclose(la[:, :3], lb[:, :3], atol=1e-5)


def test_generate_past_block_size():
    out = tiny().eval().generate(torch.zeros((1, 1), dtype=torch.long), 20)
    assert out.shape == (1, 21)


def test_save_load_roundtrip(tmp_path):
    m = tiny().eval()
    save(m, list("abcdefghij"), tmp_path)
    m2, chars = load(tmp_path)
    x = torch.randint(10, (1, 8))
    assert chars == list("abcdefghij")
    assert torch.allclose(m(x)[0], m2(x)[0])


def test_cached_forward_matches_full_forward():
    m = TinyGPT(vocab_size=10, block_size=16, d_model=16, n_head=2, n_layer=2).eval()
    x = torch.randint(10, (2, 12))
    full, _ = m(x)
    logits, cache = m._forward_cached(x[:, :5], None)
    assert torch.allclose(logits, full[:, 4], atol=1e-5)
    for i in range(5, 12):
        logits, cache = m._forward_cached(x[:, i:i + 1], cache)
        assert torch.allclose(logits, full[:, i], atol=1e-5)


def test_generate_matches_uncached_sampling_within_block():
    m = TinyGPT(vocab_size=10, block_size=32, d_model=16, n_head=2, n_layer=2).eval()
    start = torch.tensor([[1, 2, 3]])
    torch.manual_seed(0)
    cached = m.generate(start, 20)
    torch.manual_seed(0)
    idx = start
    with torch.no_grad():
        for _ in range(20):
            probs = torch.softmax(m(idx)[0][:, -1], dim=-1)
            idx = torch.cat([idx, torch.multinomial(probs, 1)], dim=1)
    assert torch.equal(cached, idx)


def test_generate_long_prompt_and_cache_rebuild():
    m = tiny().eval()
    out = m.generate(torch.randint(10, (1, 30)), 25)  # prompt longer than block_size, many rebuilds
    assert out.shape == (1, 55)


def test_seeded_generation_is_reproducible():
    m = tiny().eval()
    start = torch.zeros((1, 1), dtype=torch.long)
    a = m.generate(start, 30, generator=torch.Generator().manual_seed(1))
    b = m.generate(start, 30, generator=torch.Generator().manual_seed(1))
    c = m.generate(start, 30, generator=torch.Generator().manual_seed(2))
    assert torch.equal(a, b) and not torch.equal(a, c)
