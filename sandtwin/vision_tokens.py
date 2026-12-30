"""Image-token estimate for NVIDIA Nemotron 3.5 Super VL, re-implemented from its image processor.

Source: ``image_processing_nemotron_h_omni.py`` and ``preprocessor_config.json`` in
https://huggingface.co/nvidia/NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-BF16 (read 30 Dec 2026):
patch_size 16, downsample_ratio 0.5 (pixel-shuffle factor 2), min_num_patches 1024,
max_num_patches 13312, max_model_len 16384. Tokens per image = w_patches * h_patches / 4.
Used only for *budgeting* before a call; the ledger records the real ``usage`` the API returns.
"""

from __future__ import annotations

import math

PATCH = 16
FACTOR = 2
MIN_PATCHES = 1024
MAX_PATCHES = 13312
MAX_MODEL_LEN = 16384


def target_patches(width: int, height: int, n_images: int = 1) -> tuple[int, int]:
    """Mirror of ``_compute_target_patches`` (image path) in the reference processor."""
    if width <= 0 or height <= 0:
        raise ValueError("image size must be positive")
    budget = (MAX_MODEL_LEN - 4) * FACTOR**2
    budget = max(budget, MIN_PATCHES * n_images)
    tokens_available = max(min(budget, MAX_PATCHES), MIN_PATCHES)
    closest_h = round(height / PATCH + 0.5)
    closest_w = round(width / PATCH + 0.5)
    patches = closest_h * closest_w
    factor = min(math.sqrt(tokens_available / patches), 1.0)
    th, tw = math.floor(factor * closest_h), math.floor(factor * closest_w)
    if tokens_available > MIN_PATCHES and th * tw < MIN_PATCHES:
        up = math.sqrt(MIN_PATCHES / (th * tw))
        th, tw = math.ceil(up * th), math.ceil(up * tw)
    rem = th % FACTOR
    if rem:
        inc = FACTOR - rem
        th = th + inc if (th + inc) * tw <= tokens_available else max(FACTOR, th - rem)
    rem = tw % FACTOR
    if rem:
        inc = FACTOR - rem
        tw = tw + inc if th * (tw + inc) <= tokens_available else max(FACTOR, tw - rem)
    return tw, th


def image_tokens(width: int, height: int) -> int:
    tw, th = target_patches(width, height)
    return (tw * th) // (FACTOR**2)
