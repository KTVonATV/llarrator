"""Llarrator: reads your ebooks out loud.

Answers on this computer only, unless HOST and PUBLIC_ORIGIN say otherwise.
"""
import atexit, gzip, hashlib, io, json, os, re, signal, subprocess, sys, threading, time, wave
from collections import OrderedDict
from datetime import date, timedelta
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import numpy as np
import parselmouth
from parselmouth.praat import call
from piper import PiperVoice, SynthesisConfig
import onnxruntime
import covers, voices
from auth import SESSION_DAYS, Auth, AuthError
from book import BookError, cover, parse

onnxruntime.disable_telemetry_events()  # nothing about your reading leaves this computer

HERE = Path(__file__).parent
DATA = Path(os.environ.get("LLARRATOR_DATA", HERE / "library"))
DATA.mkdir(parents=True, exist_ok=True)
EXPORTS = Path(os.environ.get("LLARRATOR_EXPORTS", HERE / "exports"))
STARTER = HERE / "starter"
WEB = HERE / "web"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml", ".png": "image/png",
         ".woff2": "font/woff2", ".ttf": "font/ttf", ".webmanifest": "application/manifest+json"}
STATIC = {"/" + p.relative_to(WEB).as_posix(): p for p in WEB.rglob("*") if p.suffix in TYPES}
STATIC["/"] = WEB / "index.html"
STATIC["/style-guide"] = WEB / "style-guide.html"
PORT = int(os.environ.get("PORT", 8765))
PUBLIC = urlparse(os.environ.get("PUBLIC_ORIGIN", ""))  # such as https://llarrator.example.com
HOSTS = {f"localhost:{PORT}", f"127.0.0.1:{PORT}", PUBLIC.netloc} - {""}
MAX_UPLOAD = 200_000_000

# id: (model file, speaker number or None, label, accent). Liveliest voices first.
VOICES = OrderedDict(
    ryan=("en_US-ryan", None, "Ryan", "American"),
    hfc_male=("en_US-hfc_male", None, "Harris", "American"),
    hfc_female=("en_US-hfc_female", None, "Faith", "American"),
    lessac=("en_US-lessac", None, "Lessac", "American"),
    bryce=("en_US-bryce", None, "Bryce", "American"),
    norman=("en_US-norman", None, "Norman, deep", "American"),
    joe=("en_US-joe", None, "Joe, deep", "American"),
    john=("en_US-john", None, "John, deep", "American"),
    kristin=("en_US-kristin", None, "Kristin", "American"),
    amy=("en_US-amy", None, "Amy, calm", "American"),
    northern=("en_GB-northern_english_male", None, "Northern English", "British"),
    cori=("en_GB-cori", None, "Cori", "British"),
    alba=("en_GB-alba", None, "Alba, Scottish", "British"),
    jenny=("en_GB-jenny_dioco", None, "Jenny", "British"),
    alan=("en_GB-alan", None, "Alan, calm and deep", "British"),
    vctk28=("en_GB-vctk", 28, "Speaker 28", "British"),
    vctk7=("en_GB-vctk", 7, "Speaker 7", "British"),
    **{f"libri{n}": ("en_US-libritts_r", n, f"Reader {n}{d}", "Volunteer audiobook readers")
       for n, d in ((105, ", deep"), (738, ", deep"), (296, ", deep"), (405, ""), (158, ""), (411, ""), (562, ", high"), (819, ", high"))},
)
# How far to stretch the natural rise and fall of the voice
EXPRESSION = {"natural": 1, "lively": 1.25, "dramatic": 1.5}
LOUDNESS = 0.105
GAINS = DATA / "volumes.json"  # measured once per voice
SAMPLE = "Here's how I sound. Settle in, get comfortable, and I'll read you a story."


def stretch_pitch(a, sr, amount):
    """Exaggerate intonation around the voice's own middle pitch, keeping the timing."""
    if amount == 1 or len(a) < sr // 3:
        return a
    m = call(parselmouth.Sound(a.astype(np.float64), sr), "To Manipulation", 0.01, 60, 400)
    tier = call(m, "Extract pitch tier")
    n = int(call(tier, "Get number of points"))
    if n < 3:
        return a
    mid = float(np.median([call(tier, "Get value at index", i + 1) for i in range(n)]))
    call(tier, "Formula", f"min(420, max(55, {mid} * (self / {mid}) ^ {amount}))")
    call([tier, m], "Replace pitch tier")
    return call(m, "Get resynthesis (overlap-add)").values[0]


class Speaker:
    def __init__(self):
        self.lock, self.models, self.cache = threading.Lock(), OrderedDict(), OrderedDict()
        self.pace = {}  # characters per second, learned while reading
        self.gains = json.loads(GAINS.read_text()) if GAINS.exists() else {}

    def say(self, voice, expression, text, pause=0.22):
        key = (voice, expression, text, pause)
        with self.lock:
            if key not in self.cache:
                self.cache[key] = self.make(voice, EXPRESSION[expression], text, pause)
                while len(self.cache) > 150:
                    self.cache.popitem(last=False)
            self.cache.move_to_end(key)
            return self.cache[key]

    def model(self, file):
        if file not in self.models:
            if not voices.have(file):
                raise BookError("This voice is still downloading. Try again in a minute, or pick another.")
            self.models[file] = PiperVoice.load(str(voices.MODELS / f"{file}-medium.onnx"))
            while len(self.models) > 3:  # keep memory use small
                self.models.popitem(last=False)
        self.models.move_to_end(file)
        return self.models[file]

    @staticmethod
    def raw(model, speaker, text):
        parts = [c.audio_float_array for c in model.synthesize(text, SynthesisConfig(speaker_id=speaker))]
        return np.concatenate(parts) if parts else np.zeros(1, np.float32)

    def make(self, voice, amount, text, pause):
        file, speaker, _, _ = VOICES[voice]
        model = self.model(file)
        sr = model.config.sample_rate
        if voice not in self.gains:  # make every voice equally loud
            t = self.raw(model, speaker, SAMPLE)
            t = t[np.abs(t) > 0.01]
            self.gains[voice] = LOUDNESS / max(0.02, float(np.sqrt(np.mean(t ** 2)))) if len(t) else 1
            GAINS.write_text(json.dumps(self.gains, indent=1))
        a = stretch_pitch(self.raw(model, speaker, text), sr, amount)
        if len(text) > 60:
            self.pace[voice] = 0.9 * self.pace.get(voice, 15) + 0.1 * len(text) / (len(a) / sr)
        a = np.concatenate([a, np.zeros(int(sr * pause))])
        # Warmth: lift the low end a little, soften the harsh top
        f = np.fft.rfftfreq(len(a), 1 / sr)
        db = 3 * np.exp(-((np.log2(np.maximum(f, 1) / 180)) ** 2) / 1.2) - 4 / (1 + np.exp(-(f - 5000) / 900))
        a = np.fft.irfft(np.fft.rfft(a) * 10 ** (db / 20), len(a)) * self.gains[voice]
        peak = np.abs(a).max()
        if peak > 0.97:
            a *= 0.97 / peak
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
            w.writeframes((a * 32767).astype("<i2").tobytes())
        return out.getvalue()


def write_json(path, obj):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w") as f:
        json.dump(obj, f)
        f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)  # a crash can't leave a half-written file


def read_json(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def fix_words(text, fixes):
    for word, say in fixes.items():
        text = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", lambda _: say, text, flags=re.I)
    return text


class Library:
    """The shelf everyone shares: books, covers and pronunciation fixes."""
    def __init__(self):
        self.lock, self.file, self.books = threading.RLock(), DATA / "library.json", {}
        self.index = read_json(self.file, {})
        for bid, m in self.index.items():  # books added by an earlier version
            if "chars" not in m:
                m["chars"] = self.sizes(self.get(bid))
                m["added"] = (DATA / f"{bid}.json").stat().st_mtime
            m.setdefault("fixes", {})

    @staticmethod
    def sizes(b):
        return [sum(len(s["t"]) for s in c["sents"]) for c in b["chapters"]]

    def save(self):
        write_json(self.file, self.index)

    def add(self, name, data):
        bid = hashlib.sha256(data).hexdigest()[:16]
        with self.lock:
            new, art = bid not in self.index, DATA / f"{bid}.jpg"
            if new:
                self.shelve(bid, parse(name, data))
            if not art.exists():
                if jpg := cover(data):
                    art.write_bytes(jpg)
                elif new and covers.ON:
                    threading.Thread(target=self.find_cover, args=(bid,), daemon=True).start()
            return {"id": bid, "new": new, "title": self.index[bid]["title"]}

    def shelve(self, bid, b):
        write_json(DATA / f"{bid}.json", b)
        self.index[bid] = {"title": b["title"], "author": b["author"], "counts": [len(c["sents"]) for c in b["chapters"]],
                           "chars": self.sizes(b), "added": time.time(), "fixes": {}}
        self.save()

    def stock(self):
        """Put the starter books on the shelf. Each is offered once, so removed ones stay removed."""
        done = read_json(DATA / "starter.json", [])
        for f in sorted(STARTER.glob("*.json.gz"), reverse=True):
            name = f.name[:-8]
            if name in done:
                continue
            b = json.loads(gzip.decompress(f.read_bytes()))
            bid = b.pop("id")
            with self.lock:
                if bid not in self.index:
                    (DATA / f"{bid}.jpg").write_bytes((STARTER / f"{name}.jpg").read_bytes())
                    self.shelve(bid, b)
                done.append(name)
                write_json(DATA / "starter.json", done)

    @staticmethod
    def art(bid):
        """When the cover last changed, or 0 without one."""
        try:
            return (DATA / f"{bid}.jpg").stat().st_mtime_ns // 1_000_000
        except FileNotFoundError:
            return 0

    def find_cover(self, bid):
        """For a book that came without a cover: use the first good match online."""
        try:
            m = self.index[bid]
            for c in covers.search(m["title"], m["author"])[:4]:
                try:
                    jpg = covers.shrink(covers.fetch(c["large"]))
                except Exception:
                    continue
                with self.lock:
                    if bid in self.index and not self.art(bid):
                        (DATA / f"{bid}.jpg").write_bytes(jpg)
                return
        except Exception as e:
            print("cover search failed:", repr(e), file=sys.stderr, flush=True)

    def set_cover(self, bid, jpg):
        """Use this cover, or the book's original again if None."""
        now, first = DATA / f"{bid}.jpg", DATA / f"{bid}.first.jpg"
        with self.lock:
            self.index[bid]
            if jpg is None:
                if first.exists():
                    os.replace(first, now)
                    os.utime(now)
                return
            if now.exists() and not first.exists():
                os.replace(now, first)
            tmp = DATA / f"{bid}.tmp"
            tmp.write_bytes(jpg)
            os.replace(tmp, now)

    def get(self, bid):
        with self.lock:
            if bid not in self.index:
                raise KeyError(bid)
            if bid not in self.books:
                self.books[bid] = json.loads((DATA / f"{bid}.json").read_text())
            return self.books[bid]

    def edit(self, bid, d):
        with self.lock:
            m = self.index[bid]
            for k in ("title", "author"):
                if k in d:
                    m[k] = str(d[k]).strip()[:300] or m[k]
            if "fixes" in d:
                m["fixes"] = {str(k).strip()[:80]: str(v).strip()[:120] for k, v in list(d["fixes"].items())[:300] if str(k).strip() and str(v).strip()}
            self.save()

    def remove(self, bid):
        with self.lock:
            del self.index[bid]
            self.books.pop(bid, None)
            self.save()
            for ext in ("json", "jpg", "first.jpg"):
                (DATA / f"{bid}.{ext}").unlink(missing_ok=True)


class User:
    """One person's places, bookmarks, stats and favorite voices."""
    def __init__(self, uid):
        self.lock, self.file = threading.RLock(), DATA / "users" / f"{int(uid)}.json"
        self.file.parent.mkdir(exist_ok=True)
        self.data = {"books": {}, "days": {}, **read_json(self.file, {})}
        self.data["settings"] = {"favorites": [], "voice": "ryan", "expression": "lively", "speed": 1, **self.data.get("settings", {})}

    def save(self):
        write_json(self.file, self.data)

    def adopt(self):
        """Give what was saved before sign-in existed to the owner, once."""
        keys = ("ch", "s", "voice", "expression", "speed", "played", "finished", "bookmarks")
        with library.lock, self.lock:
            old = {b: {k: m[k] for k in keys if k in m} for b, m in library.index.items() if "ch" in m}
            if not old:
                return
            for bid, place in old.items():
                started = place["ch"] or place["s"]
                self.data["books"].setdefault(bid, {"finished": False, "bookmarks": [], "played": library.index[bid]["added"] if started else 0, **place})
            for name, key in (("settings", "settings"), ("listening", "days")):
                self.data[key] = {**self.data[key], **read_json(DATA / f"{name}.json", {})}
            self.save()
            for m in library.index.values():
                for k in keys:
                    m.pop(k, None)
            library.save()

    def place(self, bid):
        p = {"ch": 0, "s": 0, "played": 0, "finished": False, "bookmarks": [], **{k: self.data["settings"][k] for k in ("voice", "expression", "speed")}, **self.data["books"].get(bid, {})}
        if p["voice"] not in VOICES:
            p["voice"] = "ryan"
        return p

    def progress(self, bid, d):
        with self.lock:
            m, p = library.index[bid], self.place(bid)
            ch, s, speed = int(d["ch"]), int(d["s"]), float(d["speed"])
            if not (0 <= ch < len(m["counts"]) and 0 <= s < m["counts"][ch] and d["voice"] in VOICES and d["expression"] in EXPRESSION and 0.5 <= speed <= 3):
                raise ValueError("bad progress")
            p.update(ch=ch, s=s, voice=d["voice"], expression=d["expression"], speed=speed, played=time.time())
            if d.get("done"):
                p["finished"] = True
            elif ch == s == 0:
                p["finished"] = False
            self.data["books"][bid] = p
            heard = float(d.get("listened", 0))
            if 0 < heard <= 120:
                day = date.today().isoformat()
                self.data["days"][day] = round(self.data["days"].get(day, 0) + heard, 1)
            self.save()

    def edit(self, bid, d):
        with self.lock:
            m, p = library.index[bid], self.place(bid)
            if "finished" in d:
                p["finished"] = bool(d["finished"])
            if d.get("restart"):
                p.update(ch=0, s=0, finished=False)
            if "bookmarks" in d:
                marks = {(int(c), int(s)) for c, s in d["bookmarks"][:500]}
                p["bookmarks"] = sorted([c, s] for c, s in marks if 0 <= c < len(m["counts"]) and 0 <= s < m["counts"][c])
            self.data["books"][bid] = p
            self.save()

    def set(self, d):
        with self.lock:
            mine = self.data["settings"]
            if d.get("voice") in VOICES:
                mine["voice"] = d["voice"]
            if d.get("expression") in EXPRESSION:
                mine["expression"] = d["expression"]
            if 0.5 <= float(d.get("speed", 0)) <= 3:
                mine["speed"] = float(d["speed"])
            if "favorites" in d:
                mine["favorites"] = [v for v in VOICES if v in d["favorites"]]
            self.save()

    def listing(self):
        with library.lock, self.lock:
            out = []
            for i, m in library.index.items():
                p = self.place(i)
                rest = sum(m["chars"][p["ch"] + 1:]) + m["chars"][p["ch"]] * (1 - p["s"] / m["counts"][p["ch"]])
                pace = speaker.pace.get(p["voice"], 15) * p["speed"]
                out.append({"id": i, **{k: m[k] for k in ("title", "author", "added", "fixes")}, **{k: p[k] for k in ("played", "finished", "voice", "speed")},
                            "cover": library.art(i), "done": 1 if p["finished"] else 1 - rest / max(1, sum(m["chars"])),
                            "left": rest / pace, "length": sum(m["chars"]) / pace, "export": export_name(m).exists()})
            return out

    def stats(self):
        with self.lock:
            today, days = date.today(), self.data["days"]
            week = [{"day": (today - timedelta(d)).strftime("%a"), "seconds": days.get((today - timedelta(d)).isoformat(), 0)} for d in range(6, -1, -1)]
            d, streak = today if days.get(today.isoformat(), 0) >= 60 else today - timedelta(1), 0
            while days.get(d.isoformat(), 0) >= 60:
                streak, d = streak + 1, d - timedelta(1)
            return {"week": week, "streak": streak, "finished": sum(p.get("finished", False) for b, p in self.data["books"].items() if b in library.index)}


users, users_lock = {}, threading.Lock()


def person(uid):
    with users_lock:
        if uid not in users:
            users[uid] = User(uid)
        return users[uid]


def export_name(m):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", f"{m['title']} - {m['author']}" if m["author"] else m["title"])
    return EXPORTS / f"{' '.join(name.split()).strip('. ')[:150] or 'Book'}.m4b"


class Exporter:
    """Makes one audiobook at a time in a separate low-priority process."""
    def __init__(self):
        self.lock, self.proc, self.state = threading.Lock(), None, {"state": "idle"}
        atexit.register(self.stop)

    def start(self, bid, voice, expression):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                raise BookError("Another book is being exported. Wait for it to finish first.")
            library.get(bid)
            self.state = {"state": "working", "book": bid, "progress": 0}
            self.proc = subprocess.Popen(["nice", "-n", "15", sys.executable, "-W", "ignore", str(HERE / "export.py"), bid, voice, expression],
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            threading.Thread(target=self.follow, args=(self.proc, self.state), daemon=True).start()

    @staticmethod
    def follow(proc, state):
        for line in proc.stdout:
            state["progress"] = float(line)
        err = proc.stderr.read()
        if proc.wait() == 0:
            state["state"] = "done"
        elif state["state"] != "cancelled":
            state["state"] = "failed"
            print("export failed:", err[-1500:], file=sys.stderr, flush=True)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.state["state"] = "cancelled"
            self.proc.terminate()


class CoverPicker:
    """Remembers the latest covers found for a few books, so only those pictures can be asked for."""
    def __init__(self):
        self.lock, self.found = threading.Lock(), OrderedDict()

    def search(self, bid):
        if not covers.ON:
            raise BookError("Online covers are turned off.")
        m = library.index[bid]
        try:
            out = [{**c} for c in covers.search(m["title"], m["author"])]
        except OSError:
            raise BookError("The cover catalogs can't be reached right now. Try again in a minute.")
        with self.lock:
            self.found[bid] = out
            self.found.move_to_end(bid)
            while len(self.found) > 8:
                self.found.popitem(last=False)
        return out

    def picture(self, bid, n, size):
        with self.lock:
            c = self.found[bid][n]
        try:
            return covers.shrink(covers.fetch(c[size]))
        except Exception:
            raise BookError("That cover couldn't be loaded. Try another.")


speaker, library = Speaker(), Library()
picker = CoverPicker()
exporter = Exporter()
auth = Auth(DATA, read_json, write_json)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60  # drop connections that go quiet

    def log_message(self, *a):
        pass

    def reply(self, body, kind="application/json", code=200, cache="no-store", cookies=()):
        if kind == "application/json":
            body = json.dumps(body).encode()
        self.send_response(code)
        if not self.taken and int(self.headers.get("Content-Length") or 0):
            self.close_connection = True  # unread data must not run into the next request
            self.send_header("Connection", "close")
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for c in cookies:
            self.send_header("Set-Cookie", c)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        self.taken = False
        try:
            # Other websites must not be able to reach this server through the browser
            if self.path == "/api/health" and self.command == "GET":
                return self.reply({"ok": True})
            if self.headers.get("Host") not in HOSTS:
                return self.reply({"error": "Forbidden"}, code=403)
            if self.command != "GET" and self.headers.get("X-Reader") != "1":
                self.close_connection = True
                return self.reply({"error": "Forbidden"}, code=403)
            self.route()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except (BookError, AuthError) as e:
            self.reply({"error": str(e)}, code=400)
        except (KeyError, IndexError, ValueError, TypeError):
            self.reply({"error": "Not found"}, code=404)
        except Exception as e:
            print("error:", repr(e), file=sys.stderr, flush=True)
            self.reply({"error": "Something went wrong. Details are in the terminal."}, code=500)

    do_GET = do_POST = do_DELETE = handle_any

    def body(self):
        n = int(self.headers.get("Content-Length", 0))
        if n > MAX_UPLOAD:
            self.close_connection = True
            raise BookError("That file is too large.")
        self.taken = True
        return self.rfile.read(n)

    def send_book(self, path):
        with open(path, "rb") as f:
            self.send_response(200)
            self.send_header("Content-Type", "audio/mp4")
            self.send_header("Content-Length", str(os.fstat(f.fileno()).st_size))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
            self.end_headers()
            while chunk := f.read(1 << 20):
                self.wfile.write(chunk)

    def route(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        path, m = u.path, self.command
        if m == "GET" and path in STATIC:
            p = STATIC[path]
            page = p.read_bytes()
            if path == "/":  # link previews need full addresses
                page = page.replace(b"{{origin}}", (PUBLIC.geturl().rstrip("/") or f"http://localhost:{PORT}").encode())
            return self.reply(page, TYPES[p.suffix], cache="no-cache")
        if path.startswith("/api/auth/"):
            if m == "POST" and int(self.headers.get("Content-Length") or 0) < 1000:
                self.body()
            return self.sign_in(m, path[10:])
        me = auth.who(self.cookie("llarrator_session"))
        if not me:
            return self.reply({"error": "Please sign in."}, code=401)
        mine, owner_only = person(me["id"]), lambda: me["owner"] or self.reply({"error": "Only the Plex server's owner can do that."}, code=403)
        if me["owner"]:
            mine.adopt()

        if m == "GET" and path == "/api/home":
            return self.reply({"me": {"name": me["name"], "owner": me["owner"]}, "books": mine.listing(), "stats": mine.stats(), "settings": mine.data["settings"], "export": exporter.state,
                               "voices": [{"id": k, "label": v[2], "group": v[3]} for k, v in VOICES.items() if voices.have(v[0])]})
        if m == "GET" and path == "/api/preview":
            return self.reply(speaker.say(q["voice"], q["expression"], SAMPLE), "audio/wav")
        if path == "/api/export" and m in ("GET", "DELETE"):
            if m == "DELETE":
                if owner_only() is not True:
                    return
                exporter.stop()
            return self.reply(exporter.state)
        if m == "POST" and path == "/api/settings":
            mine.set(json.loads(self.body()))
            return self.reply({})
        if m == "POST" and path == "/api/books":
            data = self.body()
            return self.reply(library.add(unquote(self.headers.get("X-Name", "")), data))
        if r := re.fullmatch(r"/api/books/([0-9a-f]{16})(?:/(progress|edit|details|export|cover|covers|download))?", path):
            bid, what = r[1], r[2]
            meta = library.index[bid]
            if m == "POST" and what == "progress":
                mine.progress(bid, json.loads(self.body()))
                return self.reply({})
            if m == "POST" and what == "edit":
                mine.edit(bid, json.loads(self.body()))
                return self.reply({})
            if (m, what) in (("POST", "details"), ("POST", "export"), ("POST", "cover"), ("GET", "covers"), ("DELETE", None)):
                d = json.loads(self.body() or b"{}") if m == "POST" else {}
                if owner_only() is not True:
                    return
                if what == "covers":
                    if "n" in q:
                        return self.reply(picker.picture(bid, abs(int(q["n"])), "small"), "image/jpeg")
                    return self.reply({"covers": [{"source": c["source"]} for c in picker.search(bid)], "changed": (DATA / f"{bid}.first.jpg").exists()})
                if what == "details":
                    library.edit(bid, d)
                elif what == "cover":
                    library.set_cover(bid, None if d.get("original") else picker.picture(bid, abs(int(d["n"])), "large"))
                elif what == "export":
                    p = mine.place(bid)
                    exporter.start(bid, p["voice"], p["expression"])
                else:
                    if exporter.state.get("book") == bid:
                        exporter.stop()
                    library.remove(bid)
                return self.reply({})
            if m == "GET" and not what:
                p = mine.place(bid)
                return self.reply({**library.get(bid), "title": meta["title"], "author": meta["author"], "place": p,
                                   "pace": speaker.pace.get(p["voice"], 15), "cover": library.art(bid)})
            if m == "GET" and what == "cover" and (DATA / f"{bid}.jpg").exists():
                return self.reply((DATA / f"{bid}.jpg").read_bytes(), "image/jpeg")
            if m == "GET" and what == "download" and export_name(meta).exists():
                return self.send_book(export_name(meta))
        if m == "GET" and (r := re.fullmatch(r"/api/audio/([0-9a-f]{16})/(\d+)/(\d+)", path)):
            text, pause = line(r[1], int(r[2]), int(r[3]))
            return self.reply(speaker.say(q["voice"], q["expression"], text, pause), "audio/wav")
        self.reply({"error": "Not found"}, code=404)

    def cookie(self, name):
        try:
            c = SimpleCookie(self.headers.get("Cookie", ""))
        except CookieError:
            return ""
        return c[name].value if name in c else ""

    def visitor(self):
        """Who is asking: the proxy's word is only taken from this network."""
        peer = self.client_address[0]
        return self.headers.get("X-Real-IP", peer) if ip_address(peer).is_private else peer

    def sign_in(self, m, step):
        secure = "; Secure" if PUBLIC.scheme == "https" and self.headers.get("Host") == PUBLIC.netloc else ""

        def cookie(name, value, age):
            return f"{name}={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={age}{secure}"
        if m == "POST" and step == "start":
            key, info = auth.begin(self.visitor())
            return self.reply(info, cookies=[cookie("llarrator_pin", key, info["expires"])])
        if m == "GET" and step == "qr":
            return self.reply(auth.qr(self.cookie("llarrator_pin")), "image/svg+xml")
        if m == "POST" and step == "check":
            done = auth.finish(self.cookie("llarrator_pin"))
            if not done:
                return self.reply({"done": False})
            return self.reply({"done": True}, cookies=[cookie("llarrator_session", done[0], SESSION_DAYS * 86400), cookie("llarrator_pin", "", 0)])
        if m == "POST" and step == "out":
            auth.sign_out(self.cookie("llarrator_session"))
            return self.reply({}, cookies=[cookie("llarrator_session", "", 0)])
        self.reply({"error": "Not found"}, code=404)


def line(bid, ch, i):
    """What to say for one sentence, and how long to pause after it."""
    sents = library.get(bid)["chapters"][ch]["sents"]
    text = sents[i]["t"]
    if i + 1 == len(sents):
        pause = 0.9
    elif sents[i + 1]["p"]:
        pause = 0.55
    else:
        pause = 0.22 if re.search(r"[.!?…:;][\"'”’)\]]*$", text) else 0.06
    return fix_words(text, library.index[bid]["fixes"]), pause


if __name__ == "__main__":
    try:
        srv = ThreadingHTTPServer((os.environ.get("HOST", "127.0.0.1"), PORT), Handler)
    except OSError:
        sys.exit(f"Port {PORT} is busy. Llarrator may already be running: http://localhost:{PORT}")
    print(f"Llarrator is running at {PUBLIC.geturl() or f'http://localhost:{PORT}'}  (press Ctrl+C to stop)", flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    if os.environ.get("STARTER_BOOKS", "1") != "0":
        threading.Thread(target=library.stock, daemon=True).start()
    threading.Thread(target=voices.fill, args=([v[0] for v in VOICES.values()],), daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
