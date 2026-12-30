"""Shrink agent screenshots (with set-of-marks boxes) into step-strip JPEGs for the bench UI.

    python scripts/make_strips.py /tmp/st_tr/shots examples/flaskr/nemotron/transfer-run1/strips TASK_ID [TASK_ID ...]
"""

import sys
from pathlib import Path

from PIL import Image

src, dst, ids = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]
n = 0
for side in ("twin", "real"):
    for tid in ids:
        for f in sorted((src / side / tid).glob("*.png")):
            out = dst / side / tid / (f.stem + ".jpg")
            out.parent.mkdir(parents=True, exist_ok=True)
            im = Image.open(f).convert("RGB")
            im = im.crop((0, 0, im.width, min(im.height, 560)))
            im.thumbnail((480, 480))
            im.save(out, "JPEG", quality=70, optimize=True)
            n += 1
print(n, "frames")
