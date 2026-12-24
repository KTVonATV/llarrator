"""Run: .venv/bin/python -W ignore tests/test_app.py"""
import os, json, sys, threading, urllib.request as U, urllib.error, shutil, tempfile, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import fake
threading.Thread(target=fake.srv.serve_forever, daemon=True).start()
BASE, bad = "http://localhost:8766", 0


def call(method, path, body=None, cookie="", head=None):
    h = {"X-Reader": "1", "Cookie": cookie, **(head or {})}
    if isinstance(body, dict): body = json.dumps(body).encode()
    try: r = U.urlopen(U.Request(BASE + path, data=body, headers=h, method=method), timeout=60)
    except urllib.error.HTTPError as e: r = e
    raw = r.read()
    try: d = json.loads(raw)
    except ValueError: d = raw
    return r.status, d, r.headers.get_all("Set-Cookie") or []


def ok(name, cond):
    global bad; bad += not cond; print("ok  " if cond else "FAIL", name)


def sign_in(who):
    fake.WHO["now"] = ""
    _, d, c = call("POST", "/api/auth/start", {}); pin = c[0].split(";")[0]
    assert call("POST", "/api/auth/check", {}, pin)[1] == {"done": False}
    fake.WHO["now"] = who
    st, d, c = call("POST", "/api/auth/check", {}, pin)
    return st, d, (c[0].split(";")[0] if c else ""), pin, c


paths = [("GET", p) for p in ("/api/home", "/api/preview?voice=norman&expression=lively", "/api/export", "/api/books/8920c32185106b53", "/api/books/8920c32185106b53/cover", "/api/books/8920c32185106b53/download", "/api/speech/8920c32185106b53/0/0?voice=norman&expression=lively")]
paths += [("POST", p) for p in ("/api/books", "/api/settings", "/api/books/8920c32185106b53/progress", "/api/books/8920c32185106b53/details", "/api/books/8920c32185106b53/export")] + [("DELETE", "/api/books/8920c32185106b53"), ("DELETE", "/api/export")]
ok("everything needs sign-in", all(call(m, p, b"{}" if m == "POST" else None)[0] == 401 for m, p in paths))
ok("made-up session refused", call("GET", "/api/home", cookie="llarrator_session=nope")[0] == 401)
ok("bad path refused", call("GET", "/../server.py")[0] == 401 and call("GET", "/auth.json")[0] == 401)
st, d, sess, pin, raw = sign_in("stranger")
ok("stranger refused", st == 400 and not sess and "access" in d["error"])
ok("another browser can't finish a sign-in", call("POST", "/api/auth/check", {})[0] == 400)
st, d, owner, pin, raw = sign_in("owner")
ok("owner gets in, cookie is protected", d == {"done": True} and "HttpOnly" in raw[0] and "SameSite=Lax" in raw[0])
ok("a code works only once", call("POST", "/api/auth/check", {}, pin)[0] == 400)
_, _, friend, _, _ = sign_in("friend")
fake.WHO.update(now="friend", typed=True)
_, d, c = call("POST", "/api/auth/start", {})
ok("the 4-character code signs in too", d["code"] == "WXYZ" and call("POST", "/api/auth/check", {}, c[0].split(";")[0])[1] == {"done": True})
fake.WHO["typed"] = False
h = call("GET", "/api/home", cookie=owner)[1]
B = "/api/books/" + fake.ALICE
alice = lambda home: next(b for b in home["books"] if b["id"] == fake.ALICE)
mine = call("GET", B, cookie=owner)[1]["place"]
ok("owner keeps the old place", h["me"]["owner"] and alice(h)["played"] > 0 and alice(h)["done"] > 0)
f = call("GET", "/api/home", cookie=friend)[1]
ok("friend sees the book but starts fresh", not f["me"]["owner"] and alice(f)["done"] == 0 and alice(f)["played"] == 0)
place = dict(ch=5, s=2, voice="cori", expression="natural", speed=1.25, listened=30)
call("POST", B + "/progress", place, friend); call("POST", B + "/edit", {"bookmarks": [[5, 2], [999, 0]]}, friend); call("POST", "/api/settings", {"favorites": ["cori", "zzz"]}, friend)
p = call("GET", B, cookie=friend)[1]["place"]; q = call("GET", B, cookie=owner)[1]["place"]; f = call("GET", "/api/home", cookie=friend)[1]; h = call("GET", "/api/home", cookie=owner)[1]
ok("friend's place, bookmarks, stats and favorites save", p["ch"] == 5 and p["bookmarks"] == [[5, 2]] and f["settings"]["favorites"] == ["cori"] and f["stats"]["week"][-1]["seconds"] == 30)
ok("owner's are not affected", q == mine and h["settings"]["favorites"] == [] and h["stats"]["week"][-1]["seconds"] == 0)
ok("friend can't edit, export, cancel or remove", [call("POST", B + "/details", {"title": "x"}, friend)[0], call("POST", B + "/export", {}, friend)[0], call("DELETE", "/api/export", cookie=friend)[0], call("DELETE", B, cookie=friend)[0]] == [403] * 4)
ok("owner can edit", call("POST", B + "/details", {"title": "Alice", "fixes": {"Alice": "Al-iss"}}, owner)[0] == 200 and call("GET", B, cookie=friend)[1]["title"] == "Alice")
ok("other sites can't post", call("POST", "/api/settings", {}, owner, {"X-Reader": ""})[0] == 403 and call("GET", "/api/home", cookie=owner, head={"Host": "evil.example"})[0] == 403)
data = Path(os.environ["LLARRATOR_DATA"]); text = (data / "auth.json").read_text()
ok("no Plex token or session token on disk", owner.split("=")[1] not in text and '"t' not in text and "authToken" not in text and oct((data / "auth.json").stat().st_mode)[-3:] == "600")
ok("health check is open and says nothing", call("GET", "/api/health", head={"Host": "10.0.0.1"})[1] == {"ok": True})
W = {"Host": "books.example.com", "X-Real-IP": "9.9.9.9"}
c = call("POST", "/api/auth/start", {}, head=W)[2]
ok("public address works, with secure cookies", call("GET", "/", head=W)[0] == 200 and "; Secure" in c[0] and "; Secure" not in raw[0])
ok("one visitor can't use up every sign-in", [call("POST", "/api/auth/start", {}, head=W)[0] for _ in range(12)][-1] == 400 and call("POST", "/api/auth/start", {}, head={**W, "X-Real-IP": "8.8.4.4"})[0] == 200)

page = call("GET", "/", head=W)[1].decode()
ok("shared links show a card, without signing in", 'og:image" content="https://books.example.com/link-card.png"' in page and "{{" not in page and call("GET", "/link-card.png", head=W)[1][:4] == b"\x89PNG")

# Speech
import struct, subprocess, time
def speech(ch, s, voice="norman"):
    st, raw, _ = call("GET", f"/api/speech/{fake.ALICE}/{ch}/{s}?voice={voice}&expression=lively", cookie=owner)
    if st != 200: return st, raw, b""
    if isinstance(raw, dict): return 500, raw, b""
    info, sound = {}, b""
    while raw:
        size = struct.unpack(">I", raw[1:5])[0]; data, kind, raw = raw[5:5 + size], raw[:1], raw[5 + size:]
        if kind == b"a": sound += data
        else: info.update(json.loads(data))
    return st, info, sound
def seconds(sound):
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "s16le", "-ar", "24000", "-"], input=sound, capture_output=True).stdout
    return len(out) / 48000, np.frombuffer(out, "<i2")
import numpy as np
book = fake.S.library.get(fake.ALICE)
for voice in ("norman", "pocket_michael"):
    if not fake.S.voices.have(fake.S.VOICES[voice][0]): print("skip", voice, "(not downloaded)"); continue
    spot = next((c, i) for c, chap in enumerate(book["chapters"]) for i in range(len(chap["sents"])) if len(fake.S.piece(fake.ALICE, c, i)) == 3)
    st, info, sound = speech(*spot, voice); long, heard_ = seconds(sound)
    ok(f"{voice}: speech arrives whole, with sentence times", st == 200 and info["done"] and info["n"] == 3 and len(info["marks"]) == 3 and info["marks"] == sorted(set(info["marks"])) and info["marks"][-1] < info["seconds"] and abs(long - info["seconds"]) < .3)
    ok(f"{voice}: a quiet moment before the first word, and speech after it", np.abs(heard_[:2400]).max() < 400 and np.abs(heard_).max() > 5000)
    t0 = time.time(); again = speech(*spot, voice)
    ok(f"{voice}: the second time is saved speech", again == (st, info, sound) and time.time() - t0 < 1)
good = True
for c, chap in enumerate(book["chapters"]):
    i = 0
    while i < len(chap["sents"]):
        n = len(fake.S.piece(fake.ALICE, c, i)); good &= n > 0 and not any(x["p"] for x in chap["sents"][i + 1:i + n]); i += n
    good &= i == len(chap["sents"])
ok("pieces cover every sentence once and never cross paragraphs", good)
listed = call("GET", "/api/home", cookie=owner)[1]["voices"]
ok("Pocket voices come first and every voice says where it comes from", all(v["source"] for v in listed) and [v["group"] for v in listed] == sorted((v["group"] for v in listed), key="Pocket TTS".__ne__))
fake.S.write_json(data / "users" / "999.json", {"settings": {"voice": "ryan"}, "books": {fake.ALICE: {"ch": 1, "s": 2, "voice": "ryan"}}})
gone = fake.S.User(999)
ok("a voice taken off the list falls back to the usual one, keeping the place", gone.data["settings"]["voice"] == gone.place(fake.ALICE)["voice"] == "pocket_michael" and (gone.place(fake.ALICE)["ch"], gone.place(fake.ALICE)["s"]) == (1, 2))
(data / "users" / "999.json").unlink()
ok("unknown sentences and voices are refused", speech(0, 99999)[0] == 404 and speech(0, 0, "nope")[0] == 404)
if fake.S.voices.have("en_US-norman"):
    import http.client as hc
    c = hc.HTTPConnection("localhost", 8766); c.request("GET", f"/api/speech/{fake.ALICE}/5/0?voice=norman&expression=natural", headers={"Cookie": owner}); r = c.getresponse(); r.read(40); r.close(); c.close()
    t0 = time.time(); st = speech(5, 30)[0]
    ok("skipping ahead stops the speech nobody wants", st == 200 and time.time() - t0 < 40 and not list((data / "speech").glob("*.tmp")))
    parts = fake.S.piece(fake.ALICE, 6, 0); done = []
    job = threading.Thread(target=lambda: done.append(fake.S.speaker.prepare("norman", "lively", parts * 4))); job.start(); time.sleep(1)
    st = speech(6, 0)[0]; job.join()
    ok("reading ahead gives way to a listener", st == 200 and done == [False] and fake.S.speaker.prepare("norman", "lively", parts) and not list((data / "speech").glob("*.tmp")))
count = lambda x: len(x) / 4.2
long = "I may there discover the wondrous power which attracts the needle and may regulate a thousand celestial observations that require only this voyage to render their seeming eccentricities consistent for ever."
ok("very long sentences get a breath, short ones don't", fake.S.pocket.breathe(long, count).count(",") == 1 and fake.S.pocket.breathe("In this way—marking it, he spoke.", count) == "In this way, marking it, he spoke.")
a = np.concatenate([np.full(24000, .3), np.zeros(9600), np.full(48000, .3), np.zeros(12000), np.full(24000, .3)]).astype(np.float32)
ok("sentence starts are found at the pauses", [round(x, 1) for x in fake.S.pocket.starts(a, ["a" * 20, "b" * 40, "c" * 20])] == [0, 1.3, 3.8])

# Starter books
import covers, io
from PIL import Image
S = fake.S
ok("twelve starter books, all with covers", len(h["books"]) == 12 and all(b["cover"] and b["title"] and b["author"] for b in h["books"]))
gone = next(b["id"] for b in h["books"] if b["title"] == "Dracula")
call("DELETE", "/api/books/" + gone, cookie=owner); S.library.stock()
ok("a removed starter book stays removed", len(S.library.index) == 11 and not list(data.glob(gone + "*")) and gone not in S.Library().index)

# Covers, with pretend catalogs
def picture(color, size=(300, 450)):
    img = Image.new("RGB", size, color); img.paste("white", (0, 0, size[0] // 2, 40)); out = io.BytesIO(); img.save(out, "PNG"); return out.getvalue()
down, asked, real = False, [], covers.fetch
def pretend(url):
    asked.append(url)
    if down: raise OSError("down")
    if "itunes" in url:
        art = lambda n: f"https://is1-ssl.mzstatic.com/{n}/100x100bb.jpg"
        return json.dumps({"results": [{"trackName": "Alice's Adventures in Wonderland (Illustrated)", "artistName": "Lewis Carroll", "artworkUrl100": art("good")},
                                       {"trackName": "Alice in Zombieland", "artistName": "Lewis Carroll", "artworkUrl100": art("wrong")},
                                       {"trackName": "The Llama's Tale", "artistName": "Unknown", "artworkUrl100": art("llama")}]}).encode()
    if "openlibrary.org/search" in url: return b'{"docs": []}'
    if "good" in url: return picture("red")
    if "llama" in url: return picture("blue")
    raise OSError("missing")
covers.fetch = pretend
call("POST", B + "/details", {"title": "Alice's Adventures in Wonderland"}, owner)
st, r, _ = call("GET", B + "/covers", cookie=owner)
ok("finds covers for this book and not others", st == 200 and r == {"covers": [{"source": "Apple Books"}], "changed": False})
before = call("GET", B + "/cover", cookie=owner)[1]
ok("shows a found cover", call("GET", B + "/covers?n=0", cookie=owner)[1][:2] == b"\xff\xd8" and call("GET", B + "/covers?n=5", cookie=owner)[0] == 404)
ok("friend can't change covers", call("GET", B + "/covers", cookie=friend)[0] == 403 and call("POST", B + "/cover", {"n": 0}, friend)[0] == 403)
call("POST", B + "/cover", {"n": 0}, owner); after = call("GET", B + "/cover", cookie=friend)[1]
ok("picking a cover changes it for everyone", after != before and after[:2] == b"\xff\xd8")
call("POST", B + "/cover", {"original": True}, owner)
ok("the original can come back", call("GET", B + "/cover", cookie=owner)[1] == before)
down = True
ok("catalogs being down gives a clear message", "catalogs" in call("GET", B + "/covers", cookie=owner)[1]["error"])
down = False
tale = (Path(__file__).parent / "llama-tale.txt").read_bytes()
new = call("POST", "/api/books", tale, friend, {"X-Name": "The%20Llama's%20Tale.txt"})[1]["id"]
import time
for _ in range(50):
    if S.library.art(new): break
    time.sleep(.1)
ok("a book without a cover gets one by itself", S.library.art(new) > 0)
covers.fetch = real
ok("only known cover sites are contacted", not any(map(covers.allowed, ("http://openlibrary.org/x", "https://127.0.0.1/x", "https://openlibrary.org.evil.com/x", "https://evilmzstatic.com/x", "file:///etc/passwd"))) and covers.allowed("https://ia800.us.archive.org/x"))
for junk in (b"not a picture", picture("white"), picture("red", (40, 40))):
    try: covers.shrink(junk); good = False; break
    except Exception: good = True
ok("blank, tiny and broken pictures are refused", good)
import http.client
c = http.client.HTTPConnection("localhost", 8766); good = True
for m, p, b in (("POST", "/api/auth/check", "{}"), ("POST", B + "/export", "{}"), ("POST", "/api/nothing", "{}"), ("POST", "/api/settings", "{}")):
    c.request(m, p, b, {"X-Reader": "1", "Cookie": friend}); c.getresponse().read()
    c.request("GET", "/api/home", headers={"Cookie": friend}); r = c.getresponse(); r.read(); good &= r.status == 200
ok("requests on one connection don't mix", good)
# A folder of books: one file per folder, EPUB before TXT before PDF
lib = Path(tempfile.mkdtemp(prefix="llarrator-lib-"))
tale_dir = lib / "Author" / "The Llama Tale"
tale_dir.mkdir(parents=True)
(tale_dir / "notes.txt").write_text("Chapter 1\n\nA short note that should lose to the longer book.\n")
(tale_dir / "The Llama Tale.txt").write_text("Chapter 1\n\nOnce there was a library llama named Pico. He read every book on the shelf, even the short notes.\n\nChapter 2\n\nPico finished the last page and went to sleep.\n")
pdf_bytes = b"""%PDF-1.1
1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj
2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj
3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj
4 0 obj << /Length 68 >> stream
BT /F1 12 Tf 20 100 Td (Chapter 1 The scanned llama reads.) Tj ET
endstream endobj
5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj
trailer << /Root 1 0 R >>
%%EOF
"""
(lib / "Author" / "Scan").mkdir()
(lib / "Author" / "Scan" / "Scan.pdf").write_bytes(pdf_bytes)
epub_dir = lib / "Author" / "Epub Book"
epub_dir.mkdir()
with zipfile.ZipFile(epub_dir / "Epub Book.epub", "w") as z:
    z.writestr("mimetype", "application/epub+zip")
    z.writestr("META-INF/container.xml", """<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>""")
    z.writestr("content.opf", """<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Epub Book</dc:title><dc:creator>A. Writer</dc:creator></metadata><manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/></spine></package>""")
    z.writestr("c.xhtml", "<html><body><h1>Chapter 1</h1><p>The epub llama speaks.</p></body></html>")
(epub_dir / "Epub Book.pdf").write_bytes(pdf_bytes)
starters = {i for i, m in S.library.index.items() if not m.get("source")}
S.library.scan(lib)
sources = {m.get("source"): m["title"] for m in S.library.index.values() if m.get("source")}
ok("a library folder adds one book per folder", sources.get("Author/The Llama Tale/The Llama Tale.txt") == "The Llama Tale" and "Author/The Llama Tale/notes.txt" not in sources)
ok("EPUB is preferred over PDF in the same folder", sources.get("Author/Epub Book/Epub Book.epub") == "Epub Book" and "Author/Epub Book/Epub Book.pdf" not in sources)
ok("a PDF-only folder is imported", sources.get("Author/Scan/Scan.pdf") == "Scan")
gone = next(i for i, m in S.library.index.items() if m.get("source") == "Author/The Llama Tale/The Llama Tale.txt")
S.library.remove(gone); S.library.scan(lib)
ok("a removed library book stays removed", gone not in S.library.index)
shutil.rmtree(tale_dir)
# Files that go missing: the book stays, marked, until its file is back or the owner deletes it
at = lambda src: next((i for i, m in S.library.index.items() if m.get("source") == src), None)
missing = lambda who=owner: {b["id"]: b["missing"] for b in call("GET", "/api/home", cookie=who)[1]["books"] if b["missing"]}
clear = lambda ids, who=owner: call("POST", "/api/books/remove-missing", {"books": ids}, who)
E, P = "Author/Epub Book/Epub Book.epub", "Author/Scan/Scan.pdf"
epub, pdf, count = at(E), at(P), len(S.library.index)
S.library.edit(epub, {"title": "My Title", "fixes": {"llama": "yama"}}); S.library.scan(lib)
ok("nothing is missing while the files are there", missing() == {})
away = lib.with_name(lib.name + "-away"); lib.rename(away); S.library.scan(lib)
ok("a disconnected folder marks its books and deletes none", missing() == {epub: E, pdf: P} and len(S.library.index) == count and call("GET", "/api/home", cookie=owner)[1]["offline"])
ok("a missing book can still be read", call("GET", f"/api/books/{epub}", cookie=friend)[1]["title"] == "My Title")
lib.mkdir(); S.library.scan(lib)
ok("an empty folder does the same", len(missing()) == 2 and len(S.library.index) == count)
lib.rmdir(); away.rename(lib); (lib / "Author" / "Gone").mkdir(); (lib / "Author" / "Gone" / "a.txt").write_text("Chapter 1\n\nA short llama story that was not wanted.\n")
ok("a file that is back is not deleted, even before the next scan", clear([epub, pdf])[1] == {"removed": []} and len(S.library.index) == count)
S.library.scan(lib)
ok("marks clear by themselves, and changes are kept", missing() == {} and S.library.index[epub]["title"] == "My Title" and S.library.index[epub]["fixes"] and not call("GET", "/api/home", cookie=owner)[1]["offline"])
unwanted = at("Author/Gone/a.txt"); S.library.remove(unwanted); lib.rename(away); S.library.scan(lib); away.rename(lib); S.library.scan(lib)
ok("a removed book stays removed after the folder was disconnected", unwanted not in S.library.index)
(lib / "Author" / "Epub Book").rename(lib / "Author" / "Renamed"); S.library.scan(lib)
ok("a renamed folder keeps the same book", missing() == {} and S.library.index[epub]["source"] == "Author/Renamed/Epub Book.epub" and S.library.index[epub]["title"] == "My Title")
(lib / P).write_text("not a pdf"); S.library.scan(lib)
ok("a book whose file was replaced is kept and marked", missing() == {pdf: P})
(lib / P).unlink(); S.library.scan(lib)
ok("only the missing book is marked, for everyone", missing() == missing(friend) == {pdf: P})
ok("only the owner can delete missing books", clear([pdf], friend)[0] == 403 and clear([pdf], "")[0] == 401 and pdf in S.library.index)
ok("deleting missing books leaves the rest alone", clear([pdf, epub, fake.ALICE, "nope"])[1] == {"removed": [pdf]} and pdf not in S.library.index and len(S.library.index) == count - 1 and not (data / f"{pdf}.json").exists())
(lib / P).write_bytes(pdf_bytes); S.library.scan(lib)
ok("a deleted book returns if its file does", at(P) == pdf and missing() == {})
ok("starter books stay after a library scan", starters <= set(S.library.index))
shutil.rmtree(lib)

call("POST", "/api/auth/out", {}, friend)
ok("signing out ends the session", call("GET", "/api/home", cookie=friend)[0] == 401)
for s in fake.S.auth.data["sessions"].values(): s["until"] = 0
ok("old sessions expire", call("GET", "/api/home", cookie=owner)[0] == 401)
shutil.rmtree(data); print("failures:", bad); sys.exit(bool(bad))
