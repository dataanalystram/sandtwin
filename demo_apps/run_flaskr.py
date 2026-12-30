"""Run the vendored Flaskr demo on a port with a throwaway database (local demo subject)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "flaskr"))

from flaskr import create_app  # noqa: E402
from flaskr.db import init_db  # noqa: E402

port, db = int(sys.argv[1]), sys.argv[2]
app = create_app({"DATABASE": db, "SECRET_KEY": "local-demo-only"})
with app.app_context():
    init_db()
app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False)
