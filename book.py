"""Turn an EPUB, TXT or PDF file into chapters of sentences."""
import io, posixpath, re, subprocess, tempfile, zipfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import unquote
from covers import shrink

MAX_MEMBER = 30_000_000
MAX_LEN = 220  # longest piece sent to the voice at once


class BookError(Exception):
    """A problem worth showing to the reader as is."""


BLOCKS = set("p div h1 h2 h3 h4 h5 h6 li dt dd blockquote section article tr td th br hr pre figcaption body aside header footer".split())
SKIP = {"script", "style", "head", "svg", "sup", "rt", "rp"}


class Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.paras, self.anchors, self.buf, self.skip, self.legal = [], {}, [], 0, None

    def flush(self):
        t = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        self.buf = []
        if re.search(r"\w", t):
            self.paras.append(t)

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            self.skip += 1
        if tag in BLOCKS:
            self.flush()
        a = dict(attrs)
        if self.legal:  # inside Project Gutenberg's licence text, which nobody wants read aloud
            self.legal[1] += tag == self.legal[0]
        elif a.get("id") in ("pg-header", "pg-footer"):
            self.legal = [tag, 1]
        for k in ("id", "name"):
            if a.get(k):
                self.anchors.setdefault(a[k], len(self.paras))

    def handle_endtag(self, tag):
        if tag in SKIP:
            self.skip = max(0, self.skip - 1)
        if tag in BLOCKS:
            self.flush()
        if self.legal and tag == self.legal[0]:
            self.legal[1] -= 1
            if not self.legal[1]:
                self.legal = None

    def handle_data(self, d):
        if not self.skip and not self.legal:
            self.buf.append(d)


class NavLinks(HTMLParser):
    """Links inside the EPUB 3 table of contents."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.on, self.href, self.buf = [], False, None, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "nav":
            self.on = "toc" in (a.get("epub:type") or "") or a.get("role") == "doc-toc"
        elif tag == "a" and self.on:
            self.href, self.buf = a.get("href"), []

    def handle_endtag(self, tag):
        if tag == "nav":
            self.on = False
        elif tag == "a" and self.href:
            self.links.append((" ".join("".join(self.buf).split()), self.href))
            self.href = None

    def handle_data(self, d):
        if self.href:
            self.buf.append(d)


ABBR = set("mr mrs ms dr st prof rev hon capt col gen lt sgt jr sr vs etc e.g i.e no vol fig messrs mme mlle".split())
END = re.compile(r"[.!?…]+[\"'”’)\]]*\s+(?=[\"“‘'(\[]*[A-Z0-9])")


def sentences(p):
    out, start = [], 0
    for m in END.finditer(p):
        before = p[start:m.start()].split()
        word = before[-1].lstrip("\"“‘'([") if before else ""
        if p[m.start()] == "." and (word.lower() in ABBR or re.fullmatch(r"[A-HJ-Z]", word)):
            continue
        out.append(p[start:m.end()].strip())
        start = m.end()
    out.append(p[start:].strip())
    for s in out:
        while len(s) > MAX_LEN:
            cuts = [m.end() for m in re.finditer(r"[;:,—]\s*", s[:MAX_LEN]) if m.end() > 80]
            cut = cuts[-1] if cuts else (s.rfind(" ", 80, MAX_LEN) + 1 or MAX_LEN)
            yield s[:cut].strip()
            s = s[cut:].strip()
        if re.search(r"\w", s):
            yield s


def chapter(title, paras):
    # p marks the first sentence of a paragraph
    return {"title": title, "sents": [{"t": s, "p": i == 0} for p in paras for i, s in enumerate(sentences(p))]}


def finish(title, author, chapters):
    keep = [c for c in chapters if c["sents"] and not re.fullmatch(r"(table of )?contents\.?|(list of )?illustrations\.?|.*project gutenberg.*licen[sc]e.*", c["title"].strip(), re.I)]
    chapters = keep or [c for c in chapters if c["sents"]]
    for c in chapters:  # "A picture caption. CHAPTER II." -> "CHAPTER II."
        c["title"] = re.sub(r"^.+?(?=\bCHAPTER [IVXLC\d]+\b)", "", c["title"])
    front = 0
    while front < len(chapters) - 1 and sum(len(s["t"]) for s in chapters[front]["sents"]) < 600 and not re.match(r"chapter|letter|part|book|[ivx\d]+\b", chapters[front]["title"], re.I):
        front += 1
    if front > 1:
        chapters[:front] = [{"title": "Title Page", "sents": [s for c in chapters[:front] for s in c["sents"]]}]
    if not chapters:
        raise BookError("No readable text found. The book may be made of scanned images.")
    return {"title": title, "author": author, "chapters": chapters}


def local(e):
    return e.tag.rsplit("}", 1)[-1]


def parse_epub(data):
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise BookError("This doesn't look like a valid EPUB file.")
    names = set(z.namelist())

    def read(n):
        if n not in names:
            raise BookError(f"The EPUB is damaged: {n} is missing.")
        if z.getinfo(n).file_size > MAX_MEMBER:
            raise BookError("A file inside this EPUB is too large to open.")
        return z.read(n)

    if "META-INF/encryption.xml" in names:
        for e in ET.fromstring(read("META-INF/encryption.xml")).iter():
            # Scrambled fonts are harmless; anything else is copy protection
            if local(e) == "CipherReference" and not re.search(r"\.(ttf|otf|woff2?)$", e.get("URI", ""), re.I):
                raise BookError("This book is copy-protected (DRM), so it can't be read here.")

    try:
        opf_path = next(e.get("full-path") for e in ET.fromstring(read("META-INF/container.xml")).iter() if local(e) == "rootfile")
        opf = ET.fromstring(read(opf_path))
    except (ET.ParseError, StopIteration):
        raise BookError("The EPUB is damaged and can't be opened.")

    def resolve(base, href):
        path, _, frag = href.partition("#")
        full = posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(path))) if path else base
        return full, unquote(frag)

    title = author = ""
    items, spine, toc_id = {}, [], None
    for e in opf.iter():
        n = local(e)
        if n == "title" and not title:
            title = (e.text or "").strip()
        elif n == "creator" and not author:
            author = (e.text or "").strip()
        elif n == "item":
            items[e.get("id")] = (resolve(opf_path, e.get("href", ""))[0], e.get("properties") or "", e.get("media-type") or "")
        elif n == "spine":
            toc_id = e.get("toc")
        elif n == "itemref" and e.get("linear") != "no":
            spine.append(e.get("idref"))

    toc = []  # (title, file, anchor)
    nav = next((i[0] for i in items.values() if "nav" in i[1].split()), None)
    if nav in names:
        p = NavLinks()
        p.feed(read(nav).decode("utf-8", "replace"))
        toc = [(t, *resolve(nav, h)) for t, h in p.links]
    ncx = items[toc_id][0] if toc_id in items else None
    if not toc and ncx in names:
        try:
            for np in ET.fromstring(read(ncx)).iter():
                if local(np) == "navPoint":
                    label = next((x.text for x in np.iter() if local(x) == "text"), "") or ""
                    src = next((x.get("src") for x in np.iter() if local(x) == "content"), "")
                    toc.append((" ".join(label.split()), *resolve(ncx, src)))
        except ET.ParseError:
            pass

    # Join every file into one run of paragraphs, then cut it where the contents list says
    paras, starts, anchors = [], {}, {}
    for ref in spine:
        path = items.get(ref, ("",))[0]
        if path not in names or path == nav or path in starts:
            continue
        t = Text()
        t.feed(read(path).decode("utf-8", "replace"))
        t.close()
        t.flush()
        starts[path] = len(paras)
        anchors[path] = {k: v + len(paras) for k, v in t.anchors.items()}
        paras += t.paras

    marks = {}
    for t, path, frag in toc:
        if path in starts:
            marks.setdefault(anchors[path].get(frag, starts[path]), t)
    if len(marks) < 2:
        marks = {i: "" for i in starts.values()}
    if paras and 0 not in marks:
        marks[0] = "Opening"
    cuts = sorted(i for i in marks if i < len(paras))
    chapters = [chapter(marks[a] or paras[a][:60], paras[a:b]) for a, b in zip(cuts, cuts[1:] + [len(paras)])]
    return finish(title, author, chapters)


def gutenberg_body(text):
    """Keep the story, not the Project Gutenberg header and licence."""
    start = re.search(r"\*\*\*\s*START OF (?:THIS|THE) PROJECT GUTENBERG EBOOK.*?\*\*\*", text, re.I | re.S)
    end = re.search(r"\*\*\*\s*END OF (?:THIS|THE) PROJECT GUTENBERG EBOOK.*?\*\*\*", text, re.I | re.S)
    if start:
        text = text[start.end():]
    if end:
        text = text[:end.start()]
    return text


def parse_txt(data):
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            pass
    text = gutenberg_body(text)
    paras = [" ".join(p.split()) for p in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if re.search(r"\w", p)]
    chapters, cur, title = [], [], "Opening"
    for p in paras:
        if len(p) < 90 and re.match(r"(chapter|part|book|prologue|epilogue)\b", p, re.I):
            chapters.append(chapter(title, cur))
            cur, title = [], p
        cur.append(p)
    chapters.append(chapter(title, cur))
    return finish("", "", chapters)


def parse_pdf(data):
    """Read a PDF that already has text. Scanned pages without a text layer are refused."""
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(data)
        f.flush()
        try:
            text = subprocess.check_output(["pdftotext", "-enc", "UTF-8", "-nopgbrk", f.name, "-"], stderr=subprocess.DEVNULL, timeout=120)
        except FileNotFoundError:
            raise BookError("This server can't read PDF files yet.")
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            raise BookError("That PDF could not be read.")
    return parse_txt(text)


def parse(name, data):
    ext = name.lower().rsplit(".", 1)[-1]
    if ext == "epub":
        b = parse_epub(data)
    elif ext == "txt":
        b = parse_txt(data)
    elif ext == "pdf":
        b = parse_pdf(data)
    else:
        raise BookError("Please choose an EPUB, TXT or PDF file.")
    b["title"] = b["title"] or name.rsplit(".", 1)[0]
    return b


def cover(data):
    """The cover picture as a small JPEG, or None."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        opf_path = next(e.get("full-path") for e in ET.fromstring(z.read("META-INF/container.xml")).iter() if local(e) == "rootfile")
        els = list(ET.fromstring(z.read(opf_path)).iter())
        items = [e for e in els if local(e) == "item"]
        wanted = next((e.get("content") for e in els if local(e) == "meta" and e.get("name") == "cover"), None)
        images = [i for i in items if (i.get("media-type") or "").startswith("image/")]
        best = (next((i for i in images if "cover-image" in (i.get("properties") or "").split()), None)
                or next((i for i in images if i.get("id") == wanted), None)
                or next((i for i in images if "cover" in ((i.get("id") or "") + (i.get("href") or "")).lower()), None))
        if best is None:
            return None
        path = posixpath.normpath(posixpath.join(posixpath.dirname(opf_path), unquote(best.get("href"))))
        if z.getinfo(path).file_size > MAX_MEMBER:
            return None
        return shrink(z.read(path))
    except Exception:  # a broken cover should never stop a book from opening
        return None
