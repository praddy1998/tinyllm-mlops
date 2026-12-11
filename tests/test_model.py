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
