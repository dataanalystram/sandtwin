"""Write Original | Twin | Diff composites (one image per step) from a replay output dir, as small JPEGs.

    python scripts/make_composites.py /tmp/st_rp examples/flaskr/heldout/composites
"""

import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sandtwin.fidelity import composite  # noqa: E402
from sandtwin.workflow import Recording  # noqa: E402

run, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
ref = run / "reference" if (run / "reference").exists() else run / "real" / "recording"
ro, rt = Recording.load(ref / "recording.json"), Recording.load(run / "replay" / "recording.json")
for so, st in zip(ro.steps, rt.steps):
    tmp = out / f"step-{so.index:03d}.png"
    composite(ref / so.screenshot_file, run / "replay" / st.screenshot_file, tmp, "REAL APP", "SANDTWIN TWIN")
    im = Image.open(tmp).convert("RGB")
    im.thumbnail((1500, 1500))
    im.save(tmp.with_suffix(".jpg"), "JPEG", quality=72, optimize=True)
    tmp.unlink()
print(len(list(out.glob("*.jpg"))), "composites")
