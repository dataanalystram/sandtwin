import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FLASKR_REC = ROOT / "examples" / "flaskr" / "recording"
