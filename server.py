"""Llarrator: reads your ebooks out loud.

Answers on this computer only, unless HOST and PUBLIC_ORIGIN say otherwise.
"""
import atexit, gzip, hashlib, io, json, os, queue, re, signal, struct, subprocess, sys, tempfile, threading, time, wave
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
import covers, pocket, voices
from auth import SESSION_DAYS, Auth, AuthError
from book import BookError, cover, parse

onnxruntime.disable_telemetry_events()  # nothing about your reading leaves this computer

HERE = Path(__file__).parent
DATA = Path(os.environ.get("LLARRATOR_DATA", HERE / "library"))
DATA.mkdir(parents=True, exist_ok=True)
EXPORTS = Path(os.environ.get("LLARRATOR_EXPORTS", HERE / "exports"))
LIBRARY = Path(os.environ["LLARRATOR_LIBRARY"]) if os.environ.get("LLARRATOR_LIBRARY") else None
LIBRARY_EVERY = int(os.environ.get("LIBRARY_SCAN_SECONDS", 60))
READABLE = {".epub": 0, ".txt": 1, ".pdf": 2}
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

# Kyutai's Pocket TTS voices that may be used freely: name, what makes each as loud as the others, whose voice it is
VCTK, DONATED, LIBRIVOX = "VCTK speech collection", "Donated to Kyutai", "LibriVox reader"
POCKET = dict(
    michael=("Michael", 0.9, VCTK), george=("George", 0.96, VCTK), vera=("Vera", 0.92, VCTK), charles=("Charles", 1.19, VCTK),
    paul=("Paul", 0.91, VCTK), anna=("Anna", 0.79, VCTK), jane=("Jane", 1.02, VCTK), mary=("Mary", 0.84, VCTK),
    eve=("Eve", 0.97, VCTK), fantine=("Fantine", 0.9, VCTK), eponine=("Eponine", 0.82, VCTK), azelma=("Azelma", 0.91, VCTK),
    alba=("Alba MacKenna", 0.75, "Voice actor"), marius=("Marius", 1.76, DONATED), javert=("Javert", 2.03, DONATED),
    bill_boerst=("Bill Boerst", 1.55, LIBRIVOX), peter_yearsley=("Peter Yearsley", 1.97, LIBRIVOX),
    stuart_bell=("Stuart Bell", 3.34, LIBRIVOX), caro_davy=("Caro Davy", 1.39, LIBRIVOX),
)
# id: (model file, speaker number or None, label, what makes it, whose voice it is). Best voices first.
VOICES = OrderedDict(
    **{f"pocket_{k}": (f"pocket/{k}", None, label, "Pocket TTS", source) for k, (label, _, source) in POCKET.items()},
    norman=("en_US-norman", None, "Norman, deep", "Piper", LIBRIVOX),
    joe=("en_US-joe", None, "Joe, deep", "Piper", "Open Home Foundation"),
    kristin=("en_US-kristin", None, "Kristin", "Piper", LIBRIVOX),
    cori=("en_GB-cori", None, "Cori, British", "Piper", LIBRIVOX),
    northern=("en_GB-northern_english_male", None, "Northern English", "Piper", "Google speech collection"),
    libri105=("en_US-libritts_r", 105, "Reader 105, deep", "Piper", LIBRIVOX),
)
# How far to stretch the natural rise and fall of the voice
DEFAULT_VOICE = "pocket_michael"
EXPRESSION = {"natural": 1, "lively": 1.25, "dramatic": 1.5}
LOUDNESS = 0.105
GAINS = DATA / "volumes.json"  # measured once per voice
SPEECH = DATA / "speech"  # what was read lately, so going back is instant
SPEECH_MAX = int(os.environ.get("SPEECH_CACHE_MB", 1000)) * 1_000_000
LEAD = 0.12  # quiet before each piece, so no player can clip the first word
PIECE = 200  # characters: a few sentences read in one breath sound more natural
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


class Hushed(Exception):
    """Reading ahead was cut short because someone is listening."""


class Speaker:
    def __init__(self):
        self.listeners, self.count_lock, self.hush = 0, threading.Lock(), threading.Event()
        self.lock, self.models, self.previews = threading.Lock(), OrderedDict(), {}
        self.pace = {}  # characters per second, learned while reading
        self.gains = json.loads(GAINS.read_text()) if GAINS.exists() else {}
        self.saved = 0
        SPEECH.mkdir(exist_ok=True)

    def model(self, file):
        if file not in self.models:
            self.models[file] = PiperVoice.load(str(voices.MODELS / f"{file}-medium.onnx"))
            while len(self.models) > 3:  # keep memory use small
                self.models.popitem(last=False)
        self.models.move_to_end(file)
        return self.models[file]

    @staticmethod
    def raw(model, speaker, text):
        parts = [c.audio_float_array for c in model.synthesize(text, SynthesisConfig(speaker_id=speaker))]
        return np.concatenate(parts) if parts else np.zeros(1, np.float32)

    @staticmethod
    def check(voice):
        if not voices.have(VOICES[voice][0]):
            raise BookError("This voice is still downloading. Try again in a minute, or pick another.")

    def rate(self, voice):
        file = VOICES[voice][0]
        return pocket.SR if file.startswith("pocket/") else self.model(file).config.sample_rate

    def make(self, voice, amount, parts, stop=None):
        """Read [(text, pause after it)] out loud. Yields sound as it is made, and lists of where sentences start.

        Only one at a time: hold the lock."""
        file, speaker = VOICES[voice][:2]
        sr, texts = self.rate(voice), [text for text, _ in parts]
        yield np.zeros(int(sr * LEAD), np.float32)
        if file.startswith("pocket/"):
            done = [np.zeros(1, np.float32)]
            for a in pocket.say(file[7:], " ".join(texts), POCKET[file[7:]][1], stop):
                done.append(a)
                yield a
            if stop and stop.is_set():
                return
            whole = np.concatenate(done)
            self.learn(voice, sum(map(len, texts)), len(whole) / sr)
            yield [0, *(round(LEAD + x, 3) for x in pocket.starts(whole, texts)[1:])]
            pause = parts[-1][1]
            yield np.zeros(int(sr * (pause + (0.1 if pause > 0.1 else 0))), np.float32)
            return
        at, marks = LEAD, []
        for text, pause in parts:
            if stop and stop.is_set():
                return
            a = self.classic(voice, self.model(file), speaker, text, pause, sr, amount)
            marks.append(round(at, 3) if marks else 0)
            yield list(marks)
            yield a
            at += len(a) / sr

    def learn(self, voice, letters, seconds):
        if letters > 60:
            self.pace[voice] = 0.9 * self.pace.get(voice, 15) + 0.1 * letters / max(1, seconds)

    def classic(self, voice, model, speaker, text, pause, sr, amount):
        if voice not in self.gains:  # make every voice equally loud
            t = self.raw(model, speaker, SAMPLE)
            t = t[np.abs(t) > 0.01]
            self.gains[voice] = LOUDNESS / max(0.02, float(np.sqrt(np.mean(t ** 2)))) if len(t) else 1
            GAINS.write_text(json.dumps(self.gains, indent=1))
        a = stretch_pitch(self.raw(model, speaker, text), sr, amount)
        self.learn(voice, len(text), len(a) / sr)
        a = np.concatenate([a, np.zeros(int(sr * pause))])
        # Warmth: lift the low end a little, soften the harsh top
        f = np.fft.rfftfreq(len(a), 1 / sr)
        db = 3 * np.exp(-((np.log2(np.maximum(f, 1) / 180)) ** 2) / 1.2) - 4 / (1 + np.exp(-(f - 5000) / 900))
        a = np.fft.irfft(np.fft.rfft(a) * 10 ** (db / 20), len(a)) * self.gains[voice]
        peak = np.abs(a).max()
        return a * 0.97 / peak if peak > 0.97 else a

    def wav(self, voice, expression, parts):
        """The finished sound as (samples per second, 16-bit samples)."""
        self.check(voice)
        with self.lock:
            return self.rate(voice), b"".join(pcm(a) for a in self.make(voice, EXPRESSION[expression], parts) if not isinstance(a, list))

    def preview(self, voice, expression):
        key = (voice, "" if voice.startswith("pocket_") else expression)
        if key not in self.previews:
            sr, sound = self.wav(voice, expression, [(SAMPLE, 0.2)])
            out = io.BytesIO()
            with wave.open(out, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
                w.writeframes(sound)
            self.previews[key] = out.getvalue()
        return self.previews[key]

    def stream(self, voice, expression, parts):
        """Speech as a series of frames: a kind, a length, then the data.

        Kind "a" is a stretch of MP4 sound. Kind "j" is JSON: how many sentences this covers, where
        each starts, and "done" in the last one."""
        self.check(voice)
        file = self.file(voice, expression, parts)
        if file.exists():
            os.utime(file)
            yield file.read_bytes()
            return
        with self.count_lock:
            self.listeners += 1
            self.hush.set()
        try:
            yield frame({"n": len(parts), "marks": [0]})
            with self.lock:
                again = file.exists()  # someone else was having the same page read
                if not again:
                    yield from self.record(file, voice, expression, parts, threading.Event())
            if again:
                yield file.read_bytes()
        finally:
            with self.count_lock:
                self.listeners -= 1

    def prepare(self, voice, expression, parts):
        """Make speech for later. False if a listener needs the voice first."""
        file = self.file(voice, expression, parts)
        if file.exists():
            return True
        with self.lock:
            with self.count_lock:
                if self.listeners:
                    return False
                self.hush.clear()
            try:
                for _ in self.record(file, voice, expression, parts, self.hush):
                    pass
            except Hushed:
                return False
        return True

    @staticmethod
    def file(voice, expression, parts):
        how = "" if voice.startswith("pocket_") else expression
        return SPEECH / hashlib.sha256(json.dumps([1, voice, how, parts]).encode()).hexdigest()[:40]

    def record(self, file, voice, expression, parts, stop):
        """Yield the speech and save it, if it gets to the end."""
        fd, tmp = tempfile.mkstemp(suffix=".tmp", dir=SPEECH)
        try:
            with os.fdopen(fd, "wb") as f:
                for part in self.encode(voice, EXPRESSION[expression], parts, stop):
                    f.write(part)
                    yield part
            os.replace(tmp, file)
        finally:
            Path(tmp).unlink(missing_ok=True)
        self.saved += 1
        if self.saved % 50 == 1:
            self.tidy()

    def encode(self, voice, amount, parts, stop):
        sr, out, size = self.rate(voice), queue.Queue(), 0
        proc = subprocess.Popen(["ffmpeg", "-v", "error", "-probesize", "32", "-f", "s16le", "-ar", str(sr), "-ac", "1", "-i", "pipe:0", "-c:a", "aac", "-b:a", "64k",
                                 "-movflags", "empty_moov+default_base_moof", "-frag_duration", "400000", "-flush_packets", "1", "-f", "mp4", "pipe:1"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        def feed():
            nonlocal size
            marks = [0]
            try:
                for a in self.make(voice, amount, parts, stop):
                    if stop.is_set():
                        continue
                    if isinstance(a, list):
                        marks = a
                        out.put(frame({"n": len(parts), "marks": marks}))
                    else:
                        size += len(a)
                        proc.stdin.write(pcm(a))
                        proc.stdin.flush()
                proc.stdin.close()
                if stop.is_set():
                    raise Hushed
                drain.join()
                out.put(frame({"n": len(parts), "marks": marks, "seconds": round(size / sr, 3), "done": True}) if proc.wait() == 0 else OSError("ffmpeg could not encode the speech"))
            except Exception as e:
                out.put(e)
            out.put(None)

        def read():
            while part := proc.stdout.read1(1 << 16):
                out.put(b"a" + struct.pack(">I", len(part)) + part)
        drain, feeder = threading.Thread(target=read, daemon=True), threading.Thread(target=feed, daemon=True)
        drain.start(); feeder.start()
        try:
            while (part := out.get()) is not None:
                if isinstance(part, Exception):
                    raise part
                yield part
        finally:  # also when the listener has skipped ahead or left
            stop.set()
            if proc.poll() is None:
                proc.kill()
            feeder.join()
            drain.join()
            proc.wait()
            proc.stdout.close()

    @staticmethod
    def tidy():
        """Forget the speech nobody has listened to for longest."""
        files = sorted(((s.st_mtime, s.st_size, f) for f in SPEECH.iterdir() for s in [f.stat()] if f.suffix != ".tmp"), reverse=True)
        total = 0
        for _, size, f in files:
            total += size
            if total > SPEECH_MAX:
                f.unlink(missing_ok=True)


class ReadAhead:
    """Quietly prepares the next pages from where someone is, so a busy moment later can't interrupt."""
    FAR = 20 * 60 * 15  # characters, about 20 minutes

    def __init__(self):
        self.goal, self.news = None, threading.Event()

    def aim(self, bid, place):
        self.goal = (bid, place["ch"], place["s"], place["voice"], place["expression"])
        self.news.set()

    def run(self):
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)  # everything else goes first
        while True:
            self.news.wait()
            self.news.clear()
            try:
                self.walk(*self.goal)
            except (KeyError, IndexError):
                pass  # the book was removed
            except Exception as e:
                print("reading ahead failed:", repr(e), file=sys.stderr, flush=True)

    def walk(self, bid, ch, s, voice, expression):
        if not voices.have(VOICES[voice][0]):
            return
        chapters, size = library.get(bid)["chapters"], 0
        while size < self.FAR and ch < len(chapters) and not self.news.is_set():
            parts = piece(bid, ch, s)
            if not speaker.prepare(voice, expression, parts):
                self.news.wait(2)
                continue
            size += sum(len(text) for text, _ in parts)
            s += len(parts)
            if s >= len(chapters[ch]["sents"]):
                ch, s = ch + 1, 0


def pcm(a):
    return (np.clip(a, -1, 1) * 32767).astype("<i2").tobytes()


def frame(d):
    b = json.dumps(d).encode()
    return b"j" + struct.pack(">I", len(b)) + b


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
        self.root, self.offline = LIBRARY, False  # offline: the folder has no books in it, or can't be reached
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

    def add(self, name, data, source=None):
        bid = hashlib.sha256(data).hexdigest()[:16]
        with self.lock:
            new, art = bid not in self.index, DATA / f"{bid}.jpg"
            if new:
                self.shelve(bid, parse(name, data), source)
            elif source and not self.index[bid].get("source"):
                self.index[bid]["source"] = source
                self.save()
            if not art.exists():
                if jpg := cover(data):
                    art.write_bytes(jpg)
                elif new and covers.ON:
                    threading.Thread(target=self.find_cover, args=(bid,), daemon=True).start()
            return {"id": bid, "new": new, "title": self.index[bid]["title"]}

    def shelve(self, bid, b, source=None):
        write_json(DATA / f"{bid}.json", b)
        self.index[bid] = {"title": b["title"], "author": b["author"], "counts": [len(c["sents"]) for c in b["chapters"]],
                           "chars": self.sizes(b), "added": time.time(), "fixes": {}}
        if source:
            self.index[bid]["source"] = source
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
            m = self.index.pop(bid)
            self.books.pop(bid, None)
            self.save()
            for ext in ("json", "jpg", "first.jpg"):
                (DATA / f"{bid}.{ext}").unlink(missing_ok=True)
            if m.get("source") and not m.get("missing"):  # a scanned book stays gone until that file leaves the folder
                skipped = read_json(DATA / "skipped.json", [])
                if m["source"] not in skipped:
                    write_json(DATA / "skipped.json", [*skipped, m["source"]])

    def remove_missing(self, bids):
        """Remove these books, except any whose file has come back since the page was drawn."""
        with self.lock:
            gone = [b for b in dict.fromkeys(bids) if self.index.get(b, {}).get("missing") and not self.returned(b)]
            for bid in gone:
                self.remove(bid)
            return gone

    def returned(self, bid):
        try:
            return bool(self.root) and hashlib.sha256((self.root / self.index[bid]["source"]).read_bytes()).hexdigest()[:16] == bid
        except OSError:
            return False

    def scan(self, root=None):
        """Bring in one book from each folder of LLARRATOR_LIBRARY. EPUB first, then TXT, then PDF.

        A book whose file is gone stays on the shelf, marked as missing."""
        root = self.root = Path(root) if root else LIBRARY
        if not root:
            return 0
        skipped = set(read_json(DATA / "skipped.json", []))
        seen, files, added = set(), {}, 0
        for folder, _, names in os.walk(root):
            pick = self.pick(Path(folder), names)
            if not pick:
                continue
            rel = pick.relative_to(root).as_posix()
            seen.add(rel)
            if rel in skipped:
                continue
            try:
                data = pick.read_bytes()
                files[rel] = hashlib.sha256(data).hexdigest()[:16]
                if len(data) > MAX_UPLOAD:
                    raise BookError("That file is too large.")
                if self.add(pick.name, data, rel)["new"]:
                    added += 1
            except Exception as e:
                print("library skip:", rel, e, file=sys.stderr, flush=True)
        self.mark(root, files)
        self.offline = not seen
        if seen:  # an empty folder is more likely a disconnected drive, so what was removed is remembered
            with self.lock:
                write_json(DATA / "skipped.json", [p for p in read_json(DATA / "skipped.json", []) if p in seen])
        if added:
            print(f"Library: added {added} book{'s' if added != 1 else ''} from {root}", flush=True)
        return added

    def mark(self, root, files):
        """Note which scanned books have lost their file, and follow the ones that moved. files: {path: book id}"""
        now = {bid: rel for rel, bid in files.items()}
        with self.lock:
            before = json.dumps(self.index)
            for bid, m in self.index.items():
                if not m.get("source"):
                    continue
                here = files[m["source"]] == bid if m["source"] in files else os.path.isfile(root / m["source"])
                if not here and bid in now:
                    m["source"], here = now[bid], True
                m.pop("missing", None)
                if not here:
                    m["missing"] = True
            if json.dumps(self.index) != before:
                self.save()

    @staticmethod
    def pick(folder, names):
        found = []
        for name in names:
            path = folder / name
            ext = path.suffix.lower()
            if ext in READABLE and path.is_file():
                found.append((READABLE[ext], -path.stat().st_size, name.lower(), path))
        return min(found)[-1] if found else None

    def watch(self):
        while True:
            try:
                self.scan()
            except Exception as e:
                print("library scan failed:", repr(e), file=sys.stderr, flush=True)
            time.sleep(LIBRARY_EVERY)


class User:
    """One person's places, bookmarks, stats and favorite voices."""
    def __init__(self, uid):
        self.lock, self.file = threading.RLock(), DATA / "users" / f"{int(uid)}.json"
        self.file.parent.mkdir(exist_ok=True)
        self.data = {"books": {}, "days": {}, **read_json(self.file, {})}
        self.data["settings"] = {"favorites": [], "voice": DEFAULT_VOICE, "expression": "lively", "speed": 1, **self.data.get("settings", {})}
        if self.data["settings"]["voice"] not in VOICES:  # it was taken off the list
            self.data["settings"]["voice"] = DEFAULT_VOICE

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
            p["voice"] = DEFAULT_VOICE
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
                            "cover": library.art(i), "missing": m["source"] if m.get("missing") else "", "done": 1 if p["finished"] else 1 - rest / max(1, sum(m["chars"])),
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


speaker, library, reader = Speaker(), Library(), ReadAhead()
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

    def send_speech(self, frames):
        part = next(frames)  # problems with the request show up here, before anything is sent
        self.send_response(200)
        for k, v in (("Content-Type", "application/octet-stream"), ("Transfer-Encoding", "chunked"), ("Cache-Control", "no-store"),
                     ("X-Accel-Buffering", "no"), ("X-Content-Type-Options", "nosniff")):
            self.send_header(k, v)
        self.end_headers()
        try:
            while part:
                self.wfile.write(b"%x\r\n%b\r\n" % (len(part), part))
                part = next(frames, None)
            self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as e:  # the missing end tells the page to ask again
            print("speech failed:", repr(e), file=sys.stderr, flush=True)
            self.close_connection = True
        finally:
            frames.close()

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
            return self.reply({"me": {"name": me["name"], "owner": me["owner"]}, "books": mine.listing(), "stats": mine.stats(), "settings": mine.data["settings"], "export": exporter.state, "offline": library.offline,
                               "voices": [{"id": k, "label": v[2], "group": v[3], "source": v[4]} for k, v in VOICES.items() if voices.have(v[0])]})
        if m == "GET" and path == "/api/preview":
            return self.reply(speaker.preview(q["voice"], q["expression"]), "audio/wav")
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
        if m == "POST" and path == "/api/books/remove-missing":
            bids = [str(b) for b in json.loads(self.body())["books"]]
            if owner_only() is not True:
                return
            gone = library.remove_missing(bids)
            if exporter.state.get("book") in gone:
                exporter.stop()
            return self.reply({"removed": gone})
        if r := re.fullmatch(r"/api/books/([0-9a-f]{16})(?:/(progress|edit|details|export|cover|covers|download))?", path):
            bid, what = r[1], r[2]
            meta = library.index[bid]
            if m == "POST" and what == "progress":
                mine.progress(bid, json.loads(self.body()))
                reader.aim(bid, mine.place(bid))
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
                reader.aim(bid, p)
                return self.reply({**library.get(bid), "title": meta["title"], "author": meta["author"], "place": p,
                                   "pace": speaker.pace.get(p["voice"], 15), "cover": library.art(bid)})
            if m == "GET" and what == "cover" and (DATA / f"{bid}.jpg").exists():
                return self.reply((DATA / f"{bid}.jpg").read_bytes(), "image/jpeg")
            if m == "GET" and what == "download" and export_name(meta).exists():
                return self.send_book(export_name(meta))
        if m == "GET" and (r := re.fullmatch(r"/api/speech/([0-9a-f]{16})/(\d+)/(\d+)", path)):
            return self.send_speech(speaker.stream(q["voice"], q["expression"], piece(r[1], int(r[2]), int(r[3]))))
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


def piece(bid, ch, s):
    """The sentences to read in one go, starting with this one: the rest of its part of the paragraph."""
    sents = library.get(bid)["chapters"][ch]["sents"]
    sents[s]
    first = s
    while first and not sents[first]["p"]:
        first -= 1
    size, end = 0, first
    while end < len(sents) and (end == first or not sents[end]["p"]):
        if size and size + len(sents[end]["t"]) > PIECE:
            if end > s:
                break
            size = 0
        size += len(sents[end]["t"])
        end += 1
    return [line(bid, ch, i) for i in range(s, end)]


if __name__ == "__main__":
    try:
        srv = ThreadingHTTPServer((os.environ.get("HOST", "127.0.0.1"), PORT), Handler)
    except OSError:
        sys.exit(f"Port {PORT} is busy. Llarrator may already be running: http://localhost:{PORT}")
    print(f"Llarrator is running at {PUBLIC.geturl() or f'http://localhost:{PORT}'}  (press Ctrl+C to stop)", flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    if os.environ.get("STARTER_BOOKS", "1") != "0":
        threading.Thread(target=library.stock, daemon=True).start()
    if LIBRARY:
        threading.Thread(target=library.watch, daemon=True).start()
    threading.Thread(target=voices.fill, args=([v[0] for v in VOICES.values()],), daemon=True).start()
    for f in SPEECH.glob("*.tmp"):  # left behind if the power went out
        f.unlink()
    threading.Thread(target=reader.run, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
