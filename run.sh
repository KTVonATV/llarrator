#!/usr/bin/env bash
# Starts Llarrator and opens it in your browser. Sets itself up on first run.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
if ! .venv/bin/python -c 'import piper, numpy, parselmouth, PIL, segno, pocket_tts' 2>/dev/null; then
  echo "Setting up (first run only)..."
  rm -rf .venv .tools
  python3 -m venv .tools && .tools/bin/pip install -q uv
  .tools/bin/uv venv -q --python 3.12 .venv
  .tools/bin/uv pip install -q --index-strategy unsafe-best-match --python .venv/bin/python -r requirements.txt
fi
command -v ffmpeg >/dev/null || { echo "Llarrator needs ffmpeg. Install it with your package manager, then run this again."; exit 1; }
if [ -z "${NO_OPEN:-}" ]; then (sleep 2; xdg-open "http://localhost:${PORT:-8765}" >/dev/null 2>&1) & fi
exec .venv/bin/python -W ignore server.py
