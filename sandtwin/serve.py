"""Start a twin or a demo subject app as a SEPARATE process on a free port, and stop it by PID.

Why a process and not a thread: Playwright runs in the caller; keeping servers out of that process
means a hung browser never takes the server down with it (and vice versa), and cleanup is a kill of
one known process group, never a pattern match.

CLI:  python -m sandtwin.serve twin  --dir TWIN_DIR [--data DATA_DIR] [--port N]
      python -m sandtwin.serve flaskr [--db PATH] [--port N]
"""

from __future__ import annotations

import argparse
import os
import secrets
import signal
import socket
import subprocess  # nosec B404 - fixed argv, no shell
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class Server:
    proc: subprocess.Popen
    url: str
    log_path: Path
    control_token: str = ""

    def control_headers(self, sid: str = "default") -> dict[str, str]:
        h = {"X-Twin-Sid": sid}
        if self.control_token:
            h["X-Twin-Control"] = self.control_token
        return h

    @property
    def pid(self) -> int:
        return self.proc.pid

    def stop(self, grace: float = 5.0) -> None:
        if self.proc.poll() is not None:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)  # own session → only this server's group
        except ProcessLookupError:
            return
        try:
            self.proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid, signal.SIGKILL)
            self.proc.wait(timeout=grace)

    def __enter__(self) -> Server:
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()


def wait_ready(url: str, timeout: float = 20.0, proc: subprocess.Popen | None = None) -> None:
    end = time.monotonic() + timeout
    last = ""
    while time.monotonic() < end:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"server exited early with code {proc.returncode}")
        try:
            r = httpx.get(url, timeout=1.0, trust_env=False)  # local only: never via a proxy
            if r.status_code < 500:
                return
            last = f"HTTP {r.status_code}"
        except httpx.HTTPError as e:
            last = type(e).__name__
        time.sleep(0.15)
    raise TimeoutError(f"{url} not ready after {timeout}s ({last})")


def _spawn(argv: list[str], url: str, ready_path: str, log_dir: Path | None, env: dict[str, str] | None, timeout: float,
           control_token: str = "") -> Server:
    log_dir = Path(log_dir or tempfile.mkdtemp(prefix="sdtw_srv_"))
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"server-{url.rsplit(':', 1)[1]}.log"
    fh = open(log_path, "wb")  # noqa: SIM115 - handed to the child
    proc = subprocess.Popen(argv, stdout=fh, stderr=subprocess.STDOUT, cwd=ROOT, env={**os.environ, **(env or {})},  # nosec B603
                            start_new_session=True)
    fh.close()
    srv = Server(proc, url, log_path, control_token)
    try:
        wait_ready(url + ready_path, timeout, proc)
    except Exception:
        srv.stop()
        raise
    return srv


def start_twin(twin_dir: str | Path, data_dir: str | Path | None = None, port: int | None = None,
               log_dir: Path | None = None, timeout: float = 20.0) -> Server:
    port = port or free_port()
    argv = [sys.executable, "-m", "sandtwin.serve", "twin", "--dir", str(Path(twin_dir).resolve()), "--port", str(port)]
    if data_dir:
        argv += ["--data", str(Path(data_dir).resolve())]
    token = secrets.token_urlsafe(24)  # passed by env, never on argv (argv is visible in ps)
    return _spawn(argv, f"http://127.0.0.1:{port}", "/__twin/health", log_dir, {"SANDTWIN_CONTROL_TOKEN": token}, timeout, token)


def start_spa_twin(twin_dir: str | Path, port: int | None = None, log_dir: Path | None = None, timeout: float = 20.0,
                   mode: str = "full") -> Server:
    """SPA twin (sandtwin.spa_twin): the app's recorded frontend + a backend faked from recorded RPC traffic."""
    port = port or free_port()
    argv = [sys.executable, "-m", "sandtwin.spa_twin", "serve", "--dir", str(Path(twin_dir).resolve()), "--port", str(port)]
    token = secrets.token_urlsafe(24)
    return _spawn(argv, f"http://127.0.0.1:{port}", "/__twin/health", log_dir, {"SANDTWIN_CONTROL_TOKEN": token, "SANDTWIN_SPA_MODE": mode, "SANDTWIN_SINGLE_SESSION": "1"},
                  timeout, token)


def start_flaskr(db: str | Path | None = None, port: int | None = None, log_dir: Path | None = None, timeout: float = 20.0) -> Server:
    port = port or free_port()
    db = Path(db or Path(tempfile.mkdtemp(prefix="sdtw_flaskr_")) / "flaskr.sqlite")
    argv = [sys.executable, str(ROOT / "demo_apps" / "run_flaskr.py"), str(port), str(db)]
    return _spawn(argv, f"http://127.0.0.1:{port}", "/auth/login", log_dir, None, timeout)


def start_memos(binary: str | Path | None = None, data_dir: str | Path | None = None, port: int | None = None,
                log_dir: Path | None = None, timeout: float = 30.0) -> Server:
    """Memos (MIT, usememos/memos) single binary as a second demo subject. Default port 5230 if free."""
    binary = Path(binary or os.environ.get("MEMOS_BIN", ROOT.parent / "tools" / "memos" / "memos"))
    if not binary.exists():
        raise FileNotFoundError(f"memos binary not found at {binary} (set MEMOS_BIN)")
    if port is None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            port = 5230 if s.connect_ex(("127.0.0.1", 5230)) != 0 else free_port()
    data = Path(data_dir or tempfile.mkdtemp(prefix="sdtw_memos_"))
    data.mkdir(parents=True, exist_ok=True)
    argv = [str(binary), "--addr", "127.0.0.1", "--port", str(port), "--data", str(data), "--config-apply", "off",
            "--rate-limit=false", "--log-level", "warn"]
    return _spawn(argv, f"http://127.0.0.1:{port}", "/", log_dir, None, timeout)


def exit_on_sigterm() -> None:
    """Turn SIGTERM (what `timeout` sends) into SystemExit so `with start_twin(...)` blocks stop their servers."""
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit(143)))


def _die_with_parent() -> None:
    """Child-side guard: if the process that started us dies (even by SIGKILL), exit instead of lingering."""
    import threading

    parent = os.getppid()

    def watch() -> None:
        while True:
            time.sleep(1.0)
            if os.getppid() != parent:
                os._exit(0)

    threading.Thread(target=watch, daemon=True).start()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="sandtwin.serve")
    sub = ap.add_subparsers(dest="kind", required=True)
    t = sub.add_parser("twin")
    t.add_argument("--dir", required=True)
    t.add_argument("--data")
    t.add_argument("--port", type=int, default=0)
    f = sub.add_parser("flaskr")
    f.add_argument("--db")
    f.add_argument("--port", type=int, default=0)
    a = ap.parse_args(argv)
    port = a.port or free_port()
    if a.kind == "twin":
        import uvicorn

        _die_with_parent()
        from .twin import create_twin_app

        app = create_twin_app(a.dir, a.data, secret=os.environ.get("SANDTWIN_SECRET"),
                              control_token=os.environ.get("SANDTWIN_CONTROL_TOKEN") or None)
        print(f"twin on http://127.0.0.1:{port}", flush=True)
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    else:
        db = a.db or str(Path(tempfile.mkdtemp(prefix="sdtw_flaskr_")) / "flaskr.sqlite")
        os.execv(sys.executable, [sys.executable, str(ROOT / "demo_apps" / "run_flaskr.py"), str(port), db])  # nosec B606


if __name__ == "__main__":
    main()
