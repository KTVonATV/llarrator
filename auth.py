"""Plex sign-in, the same PIN flow as LlamaAmp and DJ Llama.

Only accounts with access to one Plex server get in. The Plex token is used once
to check that, then dropped: nothing on disk can act on anyone's Plex account.
"""
import hashlib, io, json, os, re, secrets, threading, time, uuid
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import segno

PLEX = "https://plex.tv"
SESSION_DAYS = 30


class AuthError(Exception):
    """A sign-in problem worth showing as is."""


class Auth:
    def __init__(self, folder, read_json, write_json):
        self.write, self.file = write_json, folder / "auth.json"
        self.lock, self.pending = threading.Lock(), {}
        saved = read_json(self.file, {})
        self.data = {"client": str(uuid.uuid4()), "server": None, "sessions": {}, **saved}
        self.data["server"] = os.environ.get("PLEX_SERVER_ID") or self.data["server"]
        if not saved:
            self.save()

    def save(self):
        self.write(self.file, self.data)
        os.chmod(self.file, 0o600)

    # --- talking to Plex ---
    def plex(self, path, token=None, method="GET"):
        h = {"Accept": "application/json", "X-Plex-Client-Identifier": self.data["client"], "X-Plex-Product": "Llarrator", "X-Plex-Version": "1.0"}
        if token:
            h["X-Plex-Token"] = token
        try:
            with urlopen(Request(PLEX + path, headers=h, method=method), timeout=10) as r:
                return json.load(r)
        except (URLError, TimeoutError, ValueError):
            raise AuthError("Couldn't reach Plex. Check the internet connection and try again.")

    def server_id(self):
        """The one Plex server whose people may sign in. Found on this computer the first time."""
        if not self.data["server"]:
            try:
                with urlopen(os.environ.get("PLEX_URL", "http://localhost:32400") + "/identity", timeout=4) as r:
                    m = re.search(r'machineIdentifier="?([\w-]+)', r.read(4000).decode())
            except (URLError, TimeoutError):
                m = None
            if not m:
                raise AuthError("Couldn't find your Plex server on this computer. Start Plex, or set PLEX_SERVER_ID, then try again.")
            with self.lock:
                self.data["server"] = m[1]
                self.save()
        return self.data["server"]

    # --- signing in ---
    def begin(self, visitor=""):
        self.server_id()
        now = time.time()
        with self.lock:
            self.pending = {k: p for k, p in self.pending.items() if p["until"] > now}
            if len(self.pending) >= 500 or sum(p["who"] == visitor for p in self.pending.values()) >= 12:
                raise AuthError("Too many sign-ins are in progress. Try again in a few minutes.")
        pin = self.plex("/api/v2/pins?strong=true", method="POST")
        try:  # a second, 4-character code to type at plex.tv/link; the QR code works without it
            short = self.plex("/api/v2/pins", method="POST")
        except AuthError:
            short = {}
        url = "https://app.plex.tv/auth#?" + urlencode({"clientID": self.data["client"], "code": pin["code"], "context[device][product]": "Llarrator"})
        key, life = secrets.token_urlsafe(32), min(900, int(pin.get("expiresIn") or 900))
        with self.lock:
            self.pending[key] = {"pins": [int(p["id"]) for p in (pin, short) if p], "url": url, "until": now + life, "who": visitor}
        return key, {"url": url, "code": short.get("code", ""), "expires": life}

    def qr(self, key):
        p = self.pending[key]
        out = io.BytesIO()
        segno.make(p["url"], error="l", micro=False).save(out, kind="svg", scale=4, border=4, dark="#16191E", light="#FFFFFF")
        return out.getvalue()

    def finish(self, key):
        """None while waiting, else (session token, user)."""
        p = self.pending.get(key)
        if not p or p["until"] < time.time():
            raise AuthError("That sign-in expired.")
        token, failed = None, []
        for pin in p["pins"]:  # one that ran out doesn't spoil the other
            try:
                token = token or self.plex(f"/api/v2/pins/{pin}").get("authToken")
            except AuthError as e:
                failed.append(e)
        if not token:
            if len(failed) == len(p["pins"]):
                raise failed[0]
            return None
        with self.lock:
            if self.pending.pop(key, None) is None:  # already used
                raise AuthError("That sign-in expired.")
        user = self.plex("/api/v2/user", token)
        server = next((r for r in self.plex("/api/v2/resources", token) if r.get("clientIdentifier") == self.server_id()
                       and (r.get("product") == "Plex Media Server" or "server" in (r.get("provides") or "").split(","))), None)
        if not server:
            raise AuthError("That Plex account doesn't have access to this Plex server. Ask its owner to share it with you.")
        me = {"id": int(user["id"]), "name": str(user.get("username") or user.get("title") or "Plex User")[:80], "owner": server.get("owned") is True}
        session, now = secrets.token_urlsafe(32), time.time()
        with self.lock:
            live = {k: s for k, s in self.data["sessions"].items() if s["until"] > now}
            self.data["sessions"] = {**live, self.hash(session): {**me, "until": now + SESSION_DAYS * 86400}}
            self.save()
        return session, me

    @staticmethod
    def hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def who(self, token):
        s = self.data["sessions"].get(self.hash(token)) if token else None
        return s if s and s["until"] > time.time() else None

    def sign_out(self, token):
        with self.lock:
            if self.data["sessions"].pop(self.hash(token), None):
                self.save()
