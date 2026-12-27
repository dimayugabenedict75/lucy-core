"""Lets the phone app turn Lucy on (plan V8 P1). Runs on the PC from login, listens on 127.0.0.1 only and is reached
through `tailscale serve --set-path /wake`. It can do two things: say whether Lucy is up, and start her in the
background. It supervises what it starts the way the desktop app does (exit code 75 = restart)."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("LUCY_PORT_WAKE", "47827"))
LUCY_PORT = int(os.environ.get("LUCY_PORT", "47820"))
APP_ORIGINS = {"http://tauri.localhost", "https://tauri.localhost"}     # the Android app's own page; no other website
_lock = threading.Lock()
_starting = False


def lucy_up() -> bool:
    try:
        socket.create_connection(("127.0.0.1", LUCY_PORT), timeout=0.8).close()
        return True
    except OSError:
        return False


def _run_lucy() -> None:
    global _starting
    logs = ROOT / "runtime" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    app = ROOT / "desktop_tauri" / "target" / "release" / "lucy_desktop.exe"
    if app.is_file():                    # start the desktop app in the tray: it starts and supervises Lucy itself
        try:
            subprocess.Popen([str(app), "--hidden"], cwd=ROOT, stdin=subprocess.DEVNULL, env=dict(os.environ,
                                                                                                 LUCY_ROOT=str(ROOT)))
            for _ in range(200):
                if lucy_up():
                    break
                time.sleep(1)
        finally:
            _starting = False
        return
    python = Path(sys.executable).with_name("python.exe" if os.name == "nt" else Path(sys.executable).name)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), LUCY_ROOT=str(ROOT), LUCY_SUPERVISED="1",
               PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    try:
        code = 75
        while code == 75:
            with open(logs / "desktop_server.log", "ab") as log:
                code = subprocess.call([str(python), "-m", "lucy.server.server"], cwd=ROOT, env=env,
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    finally:
        _starting = False


def start() -> bool:
    """Start Lucy unless she is up or already starting. True when a start was begun."""
    global _starting
    with _lock:
        if _starting or lucy_up():
            return False
        _starting = True
    threading.Thread(target=_run_lucy, daemon=False).start()
    return True


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"      # on Windows "reuse" lets a second waker share the port


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):                      # pythonw has no console
        pass

    def _reply(self, code: int, body: dict | None = None):
        data = json.dumps(body or {}).encode()
        self.send_response(code)
        origin = self.headers.get("Origin", "")
        if origin in APP_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Headers", "X-Lucy-Wake")
            self.send_header("Access-Control-Allow-Methods", "GET, POST")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        self._reply(200)

    def do_GET(self):
        self._reply(200, {"lucy": lucy_up(), "starting": _starting})

    def do_POST(self):
        # the custom header forces a browser preflight, which only the app's origin passes
        if self.headers.get("X-Lucy-Wake") != "1" or self.headers.get("Origin", "") not in APP_ORIGINS | {""}:
            return self._reply(403)
        self._reply(200, {"started": start()})


if __name__ == "__main__":
    server = Server(("127.0.0.1", PORT), Handler)             # fails if one already runs
    server.serve_forever()
