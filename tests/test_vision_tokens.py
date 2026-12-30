import pytest

from sandtwin.vision_tokens import image_tokens, target_patches


@pytest.mark.parametrize(
    "w,h,tokens",
    [(1280, 800, 1000), (1920, 1080, 2040), (400, 300, 266), (2400, 515, 1275)],
)
def test_known_sizes(w, h, tokens):
    assert image_tokens(w, h) == tokens


def test_budget_bounds_and_even_patches():
    for w, h in [(64, 64), (8000, 8000), (5000, 300), (300, 5000)]:
        tw, th = target_patches(w, h)
        assert tw % 2 == 0 and th % 2 == 0
        assert 256 <= image_tokens(w, h) <= 13312 // 4


def test_rejects_bad_size():
    with pytest.raises(ValueError):
        image_tokens(0, 10)
