"""Downloads the voices the first time Llarrator runs."""
import os, sys, time
from pathlib import Path
from urllib.request import urlopen

SITE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en"
MODELS = Path(os.environ.get("LLARRATOR_MODELS", Path(__file__).parent / "models"))


def have(file):
    return (MODELS / f"{file}-medium.onnx").exists()


def get(file):
    region, name = file.split("-", 1)
    for ext in ("onnx.json", "onnx"):  # the model comes last, so having it means having both
        target = MODELS / f"{file}-medium.{ext}"
        if target.exists():
            continue
        part = target.with_name(target.name + ".part")
        with urlopen(f"{SITE}/{region}/{name}/medium/{target.name}", timeout=60) as r, open(part, "wb") as f:
            size = 0
            while chunk := r.read(1 << 20):
                size += f.write(chunk)
        if size != int(r.headers.get("Content-Length") or size):
            raise OSError("the download was cut short")
        os.replace(part, target)


def fill(files):
    """Get every missing voice, first ones first."""
    todo = [f for f in dict.fromkeys(files) if not have(f)]
    if todo:
        MODELS.mkdir(parents=True, exist_ok=True)
        print(f"Downloading {len(todo)} voice files (about {65 * len(todo)} MB). You can start listening after the first.", flush=True)
    for wait in (5, 30, 120, 600, 0):
        for f in list(todo):
            try:
                get(f)
                todo.remove(f)
                print("Voice ready:", f, flush=True)
            except OSError as e:
                print("Couldn't download", f, "-", e, file=sys.stderr, flush=True)
        if not todo:
            return
        time.sleep(wait)
