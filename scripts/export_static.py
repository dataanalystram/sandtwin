"""Export the read-only API as static JSON next to the built UI, for static hosting (GitHub Pages).

    python scripts/export_static.py ui/dist      # after: cd ui && VITE_STATIC=1 npm run build

Every file is produced by the same FastAPI app the server runs (TestClient), so static and live answers are identical.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

import shutil  # noqa: E402

from sandtwin.api import FILES, MEDIA, RESULTS, SPLITS, create_api  # noqa: E402


def main(out: str) -> None:
    dist = Path(out)
    c = TestClient(create_api(Path(__file__).resolve().parents[1]))
    paths = ["/api/health", "/api/subjects"]
    for subject, files in FILES.items():
        paths += [f"/api/fidelity/{subject}/{s}" for s in SPLITS if s in files]
        paths += [f"/api/{k}/{subject}" for k in ("tasks", "episodes") if k in files]
        root = Path(__file__).resolve().parents[1]
        paths += [f"/api/results/{subject}/{k}" for k in RESULTS if k in files and (root / files[k]).exists()]
    for p in paths:
        r = c.get(p)
        r.raise_for_status()
        f = dist / (p.lstrip("/") + ".json")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(r.text)
    root = Path(__file__).resolve().parents[1]
    for name, rel in MEDIA.items():
        if (root / rel).is_dir():
            shutil.copytree(root / rel, dist / "media" / name, dirs_exist_ok=True)
    print(f"exported {len(paths)} endpoints to {dist}/api and {len(MEDIA)} media folders")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "ui/dist")
