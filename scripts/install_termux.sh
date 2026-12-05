#!/usr/bin/env bash
set -euo pipefail
echo "Termux install (safe, idempotent)..."
pkg update -y
echo "Checking FFmpeg (pkg install ffmpeg if missing, with consent)..."
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "Run 'pkg install ffmpeg' manually if you want local rendering (optional)."
fi
pip install -e ".[studio]"
echo "Done for Termux. Use draft preset for low RAM."
