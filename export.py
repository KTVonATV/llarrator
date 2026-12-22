"""Read a whole book into one chaptered .m4b audiobook. Prints progress from 0 to 1."""
import io, os, subprocess, sys, tempfile, wave
import server as S

bid, voice, expression = sys.argv[1:4]
meta, book = S.library.index[bid], S.library.get(bid)
S.EXPORTS.mkdir(parents=True, exist_ok=True)
target, parent = S.export_name(meta), os.getppid()


def esc(t):
    return "".join("\\" + c if c in "=;#\\" else c for c in t.replace("\n", " "))


with tempfile.TemporaryDirectory(dir=S.EXPORTS) as tmp:
    enc, frames, done, total, marks = None, 0, 0, sum(meta["counts"]), []
    for c, chap in enumerate(book["chapters"]):
        start = frames
        for i in range(len(chap["sents"])):
            if os.getppid() != parent:  # Llarrator was closed
                sys.exit(1)
            text, pause = S.line(bid, c, i)
            w = wave.open(io.BytesIO(S.speaker.make(voice, S.EXPRESSION[expression], text, pause)))
            if enc is None:
                rate = w.getframerate()
                enc = subprocess.Popen(["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "-",
                                        "-c:a", "aac", "-b:a", "64k", f"{tmp}/a.m4a"], stdin=subprocess.PIPE)
            enc.stdin.write(w.readframes(w.getnframes()))
            frames += w.getnframes()
            done += 1
            print(round(0.98 * done / total, 4), flush=True)
        marks.append((chap["title"], start * 1000 // rate, frames * 1000 // rate))
    enc.stdin.close()
    if enc.wait():
        sys.exit("ffmpeg could not encode the audio")
    with open(f"{tmp}/meta", "w") as f:
        f.write(f";FFMETADATA1\ntitle={esc(meta['title'])}\nalbum={esc(meta['title'])}\nartist={esc(meta['author'])}\nalbum_artist={esc(meta['author'])}\n"
                f"composer=Llarrator\ngenre=Audiobook\n")
        for t, a, b in marks:
            f.write(f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={a}\nEND={b}\ntitle={esc(t)}\n")
    art = S.DATA / f"{bid}.jpg"
    pic = ["-i", str(art), "-map", "0:a", "-map", "2:v", "-c:v", "copy", "-disposition:v:0", "attached_pic"] if art.exists() else ["-map", "0:a"]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", f"{tmp}/a.m4a", "-i", f"{tmp}/meta", *pic, "-map_metadata", "1", "-map_chapters", "1",
                    "-c:a", "copy", "-movflags", "+faststart", "-f", "mp4", f"{tmp}/out.m4b"], check=True)
    os.replace(f"{tmp}/out.m4b", target)
print(1, flush=True)
