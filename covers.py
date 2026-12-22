"""Find book covers in online catalogs: Apple Books, Open Library, and Google Books if a key is set."""
import io, json, os, re, unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

ON = os.environ.get("ONLINE_COVERS", "1") != "0"
KEY = os.environ.get("GOOGLE_BOOKS_KEY", "")
# Pictures are only ever fetched from these places, even when a catalog redirects
HOSTS = ("mzstatic.com", "itunes.apple.com", "openlibrary.org", "archive.org", "books.google.com", "googleapis.com")
MAX_BYTES = 10_000_000


def allowed(url):
    u = urlparse(url)
    return u.scheme == "https" and any(u.hostname == h or (u.hostname or "").endswith("." + h) for h in HOSTS)


class Careful(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            raise ValueError("redirected somewhere unexpected")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


opener = build_opener(Careful)


def fetch(url):
    if not allowed(url):
        raise ValueError("not a known cover site")
    with opener.open(Request(url, headers={"User-Agent": "Llarrator"}), timeout=8) as r:
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("too large")
    return data


def words(t):
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower().replace("'", "")
    return re.findall(r"[a-z0-9]+", t)


def short(title):
    """The title without its subtitle."""
    return re.split(r"[:;(\[]", title)[0].strip(" ,.-") or title


def matches(title, author, t, a):
    """The same book: same main title, and the author's last name appears."""
    drop = {"the", "a", "an"}
    same = [w for w in words(short(t)) if w not in drop] == [w for w in words(short(title)) if w not in drop]
    who = words(author.split(",")[0] if "," in author else author)
    return same and (not who or who[-1] in words(a))


def apple(title, author):
    q = urlencode({"term": f"{title} {author}".strip(), "media": "ebook", "limit": 25})
    for r in json.loads(fetch(f"https://itunes.apple.com/search?{q}"))["results"]:
        if art := r.get("artworkUrl100"):
            base = art.rsplit("/", 1)[0]
            yield r.get("trackName", ""), r.get("artistName", ""), f"{base}/200x300bb.jpg", f"{base}/600x900bb.jpg"


def open_library(title, author):
    q = urlencode({"title": title, **({"author": author} if author else {}), "limit": 5, "fields": "key,title,author_name,cover_i"})
    docs = json.loads(fetch(f"https://openlibrary.org/search.json?{q}"))["docs"]
    seen = [(d.get("title", ""), " ".join(d.get("author_name", [])), d["cover_i"]) for d in docs if d.get("cover_i")]
    if docs and re.fullmatch(r"/works/OL\d+W", docs[0].get("key", "")):  # other editions of the best match
        for e in json.loads(fetch(f"https://openlibrary.org{docs[0]['key']}/editions.json?limit=60")).get("entries", []):
            if any(x.get("key") == "/languages/eng" for x in e.get("languages", [])):
                seen += [(e.get("title", ""), " ".join(docs[0].get("author_name", [])), c) for c in e.get("covers", [])[:1]]
    for t, a, c in seen:
        if isinstance(c, int) and c > 0:
            yield t, a, f"https://covers.openlibrary.org/b/id/{c}-M.jpg", f"https://covers.openlibrary.org/b/id/{c}-L.jpg"


def google(title, author):
    q = f'intitle:"{title}"' + (f' inauthor:"{author}"' if author else "")
    d = json.loads(fetch("https://www.googleapis.com/books/v1/volumes?" + urlencode({"q": q, "maxResults": 20, "printType": "books", "key": KEY})))
    for v in d.get("items", []):
        i = v["volumeInfo"]
        if i.get("imageLinks"):
            u = f"https://books.google.com/books/content?id={quote(v['id'])}&printsec=frontcover&img=1&zoom=1"
            yield i.get("title", ""), " ".join(i.get("authors", [])), u, u + "&fife=w600"


def search(title, author):
    """Covers for this book, taking turns between the catalogs. Raises OSError if none could be reached."""
    title = short(title)
    sources = [("Apple Books", apple), ("Open Library", open_library)] + ([("Google Books", google)] if KEY else [])

    def run(s):
        out = []
        try:
            for t, a, small, large in s[1](title, author):
                if matches(title, author, t, a) and small not in [o["small"] for o in out]:
                    out.append({"source": s[0], "small": small, "large": large})
        except Exception:  # one catalog being down shouldn't hide the others
            return out or None
        return out[:12]
    with ThreadPoolExecutor(3) as pool:
        found = list(pool.map(run, sources))
    if all(f is None for f in found):
        raise OSError("no catalog answered")
    lists = [f or [] for f in found]
    return [x[i] for i in range(12) for x in lists if i < len(x)][:18]


def shrink(data):
    """Any picture as a small JPEG. Raises if it isn't a usable cover."""
    from PIL import Image
    img = Image.open(io.BytesIO(data))
    if img.width < 90 or img.height < 90 or img.width * img.height > 60_000_000:
        raise ValueError("not a usable size")
    img.draft("RGB", (600, 900))
    img = img.convert("RGB")
    if max(b - a for a, b in img.getextrema()) < 12:
        raise ValueError("blank")
    img.thumbnail((600, 900))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=86)
    return out.getvalue()
