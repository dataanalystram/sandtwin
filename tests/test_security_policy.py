from pathlib import Path


def test_pillow_imagemath_is_never_used():
    """Keeps the accepted Pillow advisory (GHSA-rr9w-vmjp-9cg9, docs/SECURITY.md) unreachable."""
    assert not [p for p in Path("sandtwin").rglob("*.py") if "ImageMath" in p.read_text()]
