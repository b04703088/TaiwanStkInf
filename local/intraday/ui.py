"""盤中偵測的本機畫面：monitor.py 開一個只有自己電腦連得到的小網頁伺服器（127.0.0.1），
再用 Edge／Chrome 的「App 視窗」打開，看起來就像桌面程式。只用 Python 內建套件。"""
import json
import socket
import os
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))


class ExclusiveServer(ThreadingHTTPServer):
    """同一個連接埠只能有一份：Windows 預設允許重複綁定（SO_REUSEADDR），會變成好幾份程式同時跑、
    一起寫同一個 log。這裡關掉重用、Windows 改用 SO_EXCLUSIVEADDRUSE。"""
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class UiServer:
    def __init__(self, port, get_state, get_etf_hist=None, get_groups=None):
        self.port, self.get_state, self.get_etf_hist, self.get_groups = port, get_state, get_etf_hist, get_groups
        self.last_poll = 0.0
        self.quit = threading.Event()
        self.httpd = None

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/"

    def start(self):
        """開伺服器；連接埠已被佔用（程式已經在跑）就回傳 False"""
        ui = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, body, ctype):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                u = urlparse(self.path)
                if u.path in ("/", "/index.html"):
                    with open(os.path.join(HERE, "ui.html"), "rb") as f:
                        return self.send(200, f.read(), "text/html; charset=utf-8")
                if u.path == "/api/state":
                    ui.last_poll = time.time()
                    since = int((parse_qs(u.query).get("since") or ["0"])[0] or 0)
                    try:
                        body = json.dumps(ui.get_state(since), ensure_ascii=False, default=str).encode()
                    except Exception as e:
                        return self.send(500, str(e).encode(), "text/plain; charset=utf-8")
                    return self.send(200, body, "application/json; charset=utf-8")
                if u.path == "/api/groups":
                    try:
                        mn = float((parse_qs(u.query).get("min") or ["0"])[0] or 0)
                    except ValueError:
                        mn = 0
                    data = ui.get_groups(mn) if ui.get_groups else []
                    return self.send(200, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")
                if u.path == "/api/etf_hist":
                    data = ui.get_etf_hist() if ui.get_etf_hist else {}
                    return self.send(200, json.dumps(data).encode(), "application/json; charset=utf-8")
                self.send(404, b"not found", "text/plain")

            def do_POST(self):
                if self.path == "/api/quit":
                    ui.quit.set()
                    return self.send(200, b"ok", "text/plain")
                self.send(404, b"not found", "text/plain")

        try:
            self.httpd = ExclusiveServer(("127.0.0.1", self.port), H)
        except OSError:
            return False
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return True

    def watching(self, within=15):
        return time.time() - self.last_poll < within


def open_window(url):
    """Edge／Chrome App 視窗（沒有網址列、像桌面程式）；都找不到就用預設瀏覽器"""
    if sys.platform == "win32":
        pf = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        cands = [os.path.join(p, r"Microsoft\Edge\Application\msedge.exe") for p in pf] + \
                [os.path.join(p, r"Google\Chrome\Application\chrome.exe") for p in pf]
        for exe in cands:
            if exe and os.path.exists(exe):
                subprocess.Popen([exe, f"--app={url}", "--window-size=1520,940"])
                return
    elif sys.platform == "darwin":
        app = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if os.path.exists(app):
            subprocess.Popen([app, f"--app={url}"])
            return
    webbrowser.open(url)
