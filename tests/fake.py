"""Llarrator with a pretend Plex and a throwaway library, for testing. Port 8766."""
import json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
os.environ.update(LLARRATOR_DATA=tempfile.mkdtemp(prefix="llarrator-test-"), PORT="8766", PLEX_SERVER_ID="srv1", PUBLIC_ORIGIN="https://books.example.com")
os.environ.pop("PLEX_URL", None)
WHO = {"now": "owner"}  # who approves the next sign-in; "" means nobody yet
PEOPLE = {"owner": (1, "Olive", True), "friend": (2, "Fred", False), "stranger": (3, "Sam", None)}


class Plex(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_POST(self):
        self.answer({"id": 7, "code": "abcdefghijklmnopqrstuvwxy", "expiresIn": 900} if "strong=true" in self.path else {"id": 8, "code": "WXYZ", "expiresIn": 900})

    def do_GET(self):
        t = self.headers.get("X-Plex-Token")
        if "/pins/" in self.path:
            if WHO.get("typed") and self.path.endswith("/7"):  # signed in with the short code; the long one is gone
                return self.send_error(404)
            return self.answer({"authToken": WHO["now"] or None})
        if self.path.endswith("/user"):
            return self.answer({"id": PEOPLE[t][0], "username": PEOPLE[t][1]})
        mine = [{"product": "Plex Media Server", "provides": "server", "clientIdentifier": "other", "owned": True}]
        if PEOPLE[t][2] is not None:
            mine.append({"product": "Plex Media Server", "provides": "server", "clientIdentifier": "srv1", "owned": PEOPLE[t][2]})
        self.answer(mine)

    def answer(self, d):
        b = json.dumps(d).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


plex = ThreadingHTTPServer(("127.0.0.1", 0), Plex)
threading.Thread(target=plex.serve_forever, daemon=True).start()
import auth
auth.PLEX = f"http://127.0.0.1:{plex.server_port}"
import server as S
ALICE = "8920c32185106b53"
S.library.stock()
S.library.index[ALICE].update(ch=2, s=4, voice="ryan", expression="lively", speed=1)  # as saved before sign-in existed
srv = ThreadingHTTPServer(("127.0.0.1", 8766), S.Handler)
if __name__ == "__main__":
    threading.Thread(target=S.reader.run, daemon=True).start()
    srv.serve_forever()
