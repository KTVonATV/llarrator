"""Rebuilds starter/ from Project Gutenberg EPUBs in testbook/. Only needed to change the starter books.

The bundled files hold just the public-domain text and cover, without Project Gutenberg's name or licence."""
import gzip, hashlib, io, json
from pathlib import Path
from book import cover, parse

HERE = Path(__file__).parent
BOOKS = {  # file: (title, author)
    "alice": ("Alice's Adventures in Wonderland", "Lewis Carroll"),
    "christmas-carol": ("A Christmas Carol", "Charles Dickens"),
    "dracula": ("Dracula", "Bram Stoker"),
    "frankenstein": ("Frankenstein", "Mary Wollstonecraft Shelley"),
    "great-gatsby": ("The Great Gatsby", "F. Scott Fitzgerald"),
    "jekyll-and-hyde": ("The Strange Case of Dr. Jekyll and Mr. Hyde", "Robert Louis Stevenson"),
    "moby-dick": ("Moby Dick", "Herman Melville"),
    "pride-and-prejudice": ("Pride and Prejudice", "Jane Austen"),
    "sherlock-holmes": ("The Adventures of Sherlock Holmes", "Arthur Conan Doyle"),
    "time-machine": ("The Time Machine", "H. G. Wells"),
    "treasure-island": ("Treasure Island", "Robert Louis Stevenson"),
    "wizard-of-oz": ("The Wonderful Wizard of Oz", "L. Frank Baum"),
}
(HERE / "starter").mkdir(exist_ok=True)
for name, (title, author) in BOOKS.items():
    data = (HERE / "testbook" / f"{name}.epub").read_bytes()
    b = {**parse(name + ".epub", data), "title": title, "author": author, "id": hashlib.sha256(data).hexdigest()[:16]}
    for c in b["chapters"]:
        c["sents"] = [s for s in c["sents"] if "gutenberg" not in s["t"].lower()]
    b["chapters"] = [c for c in b["chapters"] if c["sents"]]
    (HERE / "starter" / f"{name}.json.gz").write_bytes(gzip.compress(json.dumps(b, ensure_ascii=False).encode(), 9, mtime=0))
    jpg = cover(data)
    if name == "frankenstein":  # leave off the band with Project Gutenberg's name
        from PIL import Image
        img, out = Image.open(io.BytesIO(jpg)), io.BytesIO()
        img.crop((0, 0, img.width, int(img.height * .895))).save(out, "JPEG", quality=90)
        jpg = out.getvalue()
    (HERE / "starter" / f"{name}.jpg").write_bytes(jpg)
    print(name, len(b["chapters"]), "chapters")
