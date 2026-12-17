#!/bin/bash
# Double-click to run: pick your clips folder, get edited-clips.zip next to it.
cd "$(dirname "$0")"
FOLDER=$(osascript -e 'POSIX path of (choose folder with prompt "Pick the folder with your clips" default location (path to downloads folder))') || exit 0
.venv/bin/python editor.py "$FOLDER"
ZIP="$(dirname "${FOLDER%/}")/edited-clips.zip"
[ -f "$ZIP" ] && open -R "$ZIP"
echo; read -n 1 -s -r -p "Press any key to close"
