<h1 align="center">Llarrator</h1>

<p align="center">Reads your ebooks out loud, in real time, on your own server. Pick a voice, press play, and pick up where you left off.</p>

<p align="center">
  <a href="https://github.com/jbuxxy/llarrator/actions/workflows/ci.yml"><img src="https://github.com/jbuxxy/llarrator/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/jbuxxy/llarrator/pkgs/container/llarrator"><img src="https://img.shields.io/badge/ghcr.io-jbuxxy%2Fllarrator-blue?logo=docker" alt="Docker image"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

![The library](docs/screenshots/library.jpg)

| | |
| --- | --- |
| ![Reading along](docs/screenshots/reading.jpg) | ![Voices](docs/screenshots/voices.jpg) |

<p align="center"><img src="docs/screenshots/phone.jpg" width="300" alt="Llarrator on a phone"></p>

A sibling of [Llibro](https://github.com/jbuxxy/llibro), [LlamaAmp](https://github.com/jbuxxy/llamaamp) and [DJ Llama](https://github.com/jbuxxy/dj-llama).

## Features

| Area | What's there |
|---|---|
| Books | EPUB (without DRM), TXT and PDF. A folder of books can be watched, and twelve classics come with it: remove any you don't want and they stay gone |
| Voices | 19 natural voices made with [Pocket TTS](https://github.com/kyutai-labs/pocket-tts) and 6 lighter ones made with [Piper](https://github.com/OHF-Voice/piper1-gpl), all on your own CPU. Speeds from 0.75x to 2.5x, and natural, lively or dramatic expression for the Piper voices |
| Reading | One unbroken stream, prepared about 20 minutes ahead so a busy server doesn't interrupt. Follows along sentence by sentence. Chapters, bookmarks, sleep timer, text size, pronunciation fixes |
| Covers | Books without a cover get one by themselves. Pick another from Apple Books, Open Library or Google Books |
| People | Sign in with Plex, or scan a QR code. Everyone has their own place, bookmarks, stats and favorite voices |
| Audiobooks | Saves a whole book as a chaptered `.m4b` |

## Quick start

You need a Plex server for signing in, a 64-bit Intel or AMD computer with about 2 GB of free memory, and about 5 GB of space.

```yaml
# docker-compose.yml
services:
  llarrator:
    image: ghcr.io/jbuxxy/llarrator:latest
    container_name: llarrator
    restart: unless-stopped
    ports:
      - 3007:3007
    environment:
      TZ: America/New_York
      PUBLIC_ORIGIN: https://llarrator.example.com
      PLEX_SERVER_ID: <your server's machine id>
    volumes:
      - llarrator:/data
volumes:
  llarrator:
```

```sh
docker compose up -d
```

Then open `PUBLIC_ORIGIN` and sign in with Plex. The voices (0.7 GB) download on the first start, and you can listen as soon as the first one is in.

- **Machine ID:** open `http://<plex>:32400/identity` and copy `machineIdentifier`. Only people with access to that server can sign in, and its owner manages the library.
- **Address:** Llarrator answers only at `PUBLIC_ORIGIN` and `localhost`. On a home network without a domain, use something like `http://192.168.1.10:3007`.
- **HTTPS:** put it behind a reverse proxy when it can be reached from the internet.
- **Speed:** the natural voices need roughly one free CPU core to keep up at 1x. If playback pauses to catch up, use a Piper voice, or give the container more priority with `cpu_shares: 2048`.
- **Data:** `/data` holds the books, accounts, exports and voices. Back it up. With a folder instead of a volume, make it writable for user 1000. `LLARRATOR_LIBRARY` is read for EPUB, TXT and PDF files and is never written to. If a file disappears, its book stays, marked **File Missing**, and can still be read. The library's **Missing** filter shows them all, and the owner can delete them there.

`:latest` follows `main`. Once there is a release, `:stable` is the newest one.

## Configuration

| Var | Purpose |
|---|---|
| `PUBLIC_ORIGIN` | The address people open |
| `PLEX_SERVER_ID` | Only accounts with access to this Plex server can sign in. Without it, Llarrator asks the server at `PLEX_URL` |
| `PLEX_URL` | Where to find Plex when `PLEX_SERVER_ID` isn't set (default `http://localhost:32400`) |
| `ONLINE_COVERS` | `0` turns off looking for covers online |
| `GOOGLE_BOOKS_KEY` | Optional. Adds Google Books to the cover search, which needs a free [API key](https://developers.google.com/books/docs/v1/using#APIKey) |
| `STARTER_BOOKS` | `0` starts with an empty library |
| `LLARRATOR_LIBRARY` | Folder of EPUB, TXT and PDF files to keep on the shelf. One book is taken from each folder: EPUB first, then TXT, then PDF |
| `SPEECH_CACHE_MB` | How much recent speech to keep, so going back is instant (default `1000`, about 35 hours) |
| `PORT`, `TZ` | Listen port (default `3007`), and the time zone for listening stats |

## Privacy

Your books and what you listen to stay on your server. It contacts plex.tv to sign you in, Hugging Face once to get the voices, and the cover catalogs with a book's title and author. Plex tokens are used once and never stored.

## Develop

Needs Python 3.12 and ffmpeg.

```sh
./run.sh                                          # sets itself up, then opens http://localhost:8765
.venv/bin/python -W ignore tests/test_app.py      # uses a pretend Plex and a throwaway library
```

`docs/style-guide.md` has the look; the live version is at `/style-guide`.

## License

MIT for this project's own code. It uses Piper and Praat (through Parselmouth), which are GPL-3.0, so the Docker image as a whole falls under the GPL. Each Piper voice has its own terms, listed with the [Piper voices](https://huggingface.co/rhasspy/piper-voices). Pocket TTS is by Kyutai: MIT code, and a model under CC BY 4.0. Its [voices](https://huggingface.co/kyutai/tts-voices) come from the VCTK corpus and Alba MacKenna (CC BY 4.0), and from Kyutai's voice donations and LibriVox readers (CC0). Its two non-commercial voices are left out. The starter books and their covers are in the public domain in the United States; the texts came from Project Gutenberg volunteers. Fonts are under the SIL Open Font License.

Llarrator is not affiliated with Plex, Apple, Google or Open Library.
