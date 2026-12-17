#!/bin/bash
# One-time setup on a Mac. Run:  bash setup.sh
set -e
cd "$(dirname "$0")"
if ! command -v brew >/dev/null; then
  echo "Homebrew is needed first. Install it from https://brew.sh, then run this again."; exit 1
fi
brew list ffmpeg >/dev/null 2>&1 || brew install ffmpeg
brew list python@3.12 >/dev/null 2>&1 || brew install python@3.12
PY="$(brew --prefix)/bin/python3.12"
"$PY" -m venv .venv
.venv/bin/pip install -q --upgrade pip
echo "Installing (takes a few minutes)..."
.venv/bin/pip install -q -r requirements.txt
if ! grep -q "ANTHROPIC_API_KEY=." .env 2>/dev/null; then
  echo
  echo "Paste your Anthropic API key (console.anthropic.com > API Keys) and press Enter."
  echo "(It won't show as you paste. It's saved only in this folder's .env file.)"
  read -rs KEY
  printf 'ANTHROPIC_API_KEY=%s\n' "$KEY" > .env
  chmod 600 .env
fi
chmod +x run.command
echo
echo "All set. Double-click run.command, or run:"
echo "  .venv/bin/python editor.py ~/Downloads/clips"
