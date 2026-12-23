"""Downloads the voices the first time Llarrator runs."""
import os, sys, time
from pathlib import Path
from urllib.request import urlopen

PIPER = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en"
POCKET = "https://huggingface.co/kyutai/pocket-tts-without-voice-cloning/resolve"
POCKET_VERSION, TOKENIZER_VERSION = "a7056f505a4a8ca72d8b5fb1440071d6f1a35739", "00eac05ed3d16bdc3f6b5d598874019c34a89214"
MODELS = Path(os.environ.get("LLARRATOR_MODELS", Path(__file__).parent / "models"))


def parts(file):
    """The files a voice needs, as (address, where it goes), biggest last."""
    if file.startswith("pocket/"):
        name = file[7:]
        return [(f"{POCKET}/{TOKENIZER_VERSION}/languages/english/tokenizer.json", MODELS / "pocket/tokenizer.json"),
                (f"{POCKET}/{POCKET_VERSION}/languages/english/embeddings/{name}.safetensors", MODELS / f"pocket/{name}.safetensors"),
                (f"{POCKET}/{POCKET_VERSION}/languages/english/model.safetensors", MODELS / "pocket/model.safetensors")]
    region, name = file.split("-", 1)
    return [(f"{PIPER}/{region}/{name}/medium/{file}-medium.{ext}", MODELS / f"{file}-medium.{ext}") for ext in ("onnx.json", "onnx")]


def have(file):
    return all(p.exists() for _, p in parts(file))


def get(file):
    for url, target in parts(file):
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        with urlopen(url, timeout=60) as r, open(part, "wb") as f:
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
        print(f"Downloading {len(todo)} voices, up to 1.3 GB. You can start listening after the first.", flush=True)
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
