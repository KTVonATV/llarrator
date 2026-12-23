"""The Pocket TTS voices, made by Kyutai. Runs on this computer and never goes online."""
import os, re, tempfile, threading
from pathlib import Path

import numpy as np
import voices

SR = 24000
QUIET = 0.008
_model, _states = None, {}


def load():
    global _model
    if _model is None:  # slow to load and large, so only when someone picks one of these voices
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")  # don't burn time waiting
        import pocket_tts
        home = voices.MODELS / "pocket"
        text = (Path(pocket_tts.__file__).parent / "config" / "english.yaml").read_text()
        text = re.sub(r"(?m)^weights_path: .*", f"weights_path: {home}/model.safetensors", text)
        text = re.sub(r"(?m)^weights_path_without_voice_cloning: .*\n", "", text)
        text = re.sub(r"tokenizer_path: .*", f"tokenizer_path: {home}/tokenizer.json", text)
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "english.yaml"
            config.write_text(text)
            _model = pocket_tts.TTSModel.load_model(config=config, quantize=True)
    return _model


def breathe(text, count):
    """Commas for the dashes and a breath in very long clauses, because the model can skip words in those."""
    text = re.sub(r"(?<=\w)\s*[—–]\s*(?=\w)", ", ", text)
    out = []
    for part in re.split(r"(?<=[,;:.!?])(?=\s)", text):
        if count(part) > 45:
            spots = [m.start() for m in re.finditer(r" (?=(?:and|but|or|which|who|that|as|when|where|because|to|with|in|of|for|from|by|on)\b)", part)]
            spot = min(spots, key=lambda x: abs(x - len(part) / 2), default=0)
            if spot:
                part = part[:spot] + "," + part[spot:]
        out.append(part)
    return "".join(out)


def say(name, text, gain, stop=None):
    """Yield speech as it is made, without the silence around it."""
    model = load()
    if name not in _states:
        if len(_states) > 3:
            _states.pop(next(iter(_states)))
        _states[name] = model.get_state_for_audio_prompt(voices.MODELS / f"pocket/{name}.safetensors")
    import torch
    crowded = os.getloadavg()[0] > 1.5 * (os.cpu_count() or 1)
    torch.set_num_threads(1 if crowded else 2)  # two get in each other's way on a crowded computer
    stop = stop or threading.Event()
    held, started = np.zeros(0, np.float32), False
    count = lambda x: model.flow_lm.conditioner.tokenizer(x)[0].shape[-1]
    for chunk in model.generate_audio_stream(_states[name], breathe(text, count), stop=stop):
        if stop.is_set():
            continue  # let the model wind down before anyone else uses it
        a = chunk.numpy() * gain
        a = np.where(np.abs(a) > 0.85, np.sign(a) * (0.85 + 0.12 * np.tanh((np.abs(a) - 0.85) / 0.12)), a).astype(np.float32)
        loud = np.flatnonzero(np.abs(a) > QUIET)
        if not len(loud):
            held = np.concatenate([held, a])
            continue
        if not started:
            a, held, started = np.concatenate([held, a])[max(0, len(held) + loud[0] - SR // 25):], held[:0], True
            loud = np.flatnonzero(np.abs(a) > QUIET)
        yield np.concatenate([held[:SR * 4 // 5], a[:loud[-1] + 1]])
        held = a[loud[-1] + 1:]
    tail = held[:SR // 12]
    if len(tail):
        yield tail * np.linspace(1, 0, len(tail), dtype=np.float32)


def starts(a, texts):
    """Where each sentence begins, in seconds: the pauses that best fit how long the sentences are."""
    total, size = len(a) / SR, sum(map(len, texts))
    guess = [total * sum(map(len, texts[:i])) / size for i in range(1, len(texts))]
    if not guess:
        return [0.0]
    step = SR // 50
    rms = np.sqrt(np.mean(a[:len(a) // step * step].reshape(-1, step) ** 2, axis=1))
    edge = np.flatnonzero(np.diff(np.concatenate([[0], rms < 0.01, [0]]).astype(int)))
    gaps = [(x / 50, y / 50) for x, y in zip(edge[::2], edge[1::2]) if y - x >= 4 and x and y < len(rms)]
    if len(gaps) < len(guess):
        return [0.0, *guess]
    # best[j]: the cheapest way to place the breaks so far with the latest in gap j
    best = [(0, ())] * len(gaps)
    for n, g in enumerate(guess):
        cost = [abs(y - g) - 2.5 * min(y - x, 0.7) for x, y in gaps]
        best = [min(((c + cost[j], w + (j,)) for c, w in (best[:j] if n else [(0, ())])), default=(1e9, ())) for j in range(len(gaps))]
    pick = min(best)[1]
    return [0.0, *(max(gaps[j][0], gaps[j][1] - 0.06) for j in pick)]
