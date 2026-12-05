#!/usr/bin/env bash
# Safe, idempotent installer for Linux/macOS. Never silently installs FFmpeg.
set -euo pipefail
echo "Checking Python..."
python3 --version || { echo "Install Python 3.10+"; exit 1; }
echo "Checking FFmpeg..."
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "FFmpeg not found. Install manually: https://ffmpeg.org or 'apt install ffmpeg' / 'brew install ffmpeg'"
  echo "Skipping FFmpeg install (explicit consent required)."
else
  ffmpeg -version | head -n1
fi
echo "Installing Daddy Kaido..."
pip install -e ".[studio]" || pip install -e .
echo "Done. Run: daddykaido setup && daddykaido studio --open"
