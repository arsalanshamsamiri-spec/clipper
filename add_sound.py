#!/usr/bin/env python3
"""
Add a sound to the library from a YouTube / TikTok link or an MP3 link or file.

  .venv/bin/python add_sound.py "https://www.youtube.com/shorts/ID" lacy_bg "hype background for a funny replay" --start 2 --end 7
  .venv/bin/python add_sound.py ~/Downloads/thing.mp3 my_sound "when to use it"

--start / --end cut out just the part you want (seconds). --volume sets how loud it plays (default 0.7).
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    ap = argparse.ArgumentParser(description="Add a sound effect to sounds.json")
    ap.add_argument("source", help="YouTube/TikTok link, MP3 link, or a file on your Mac")
    ap.add_argument("name", help="short name, e.g. ocean_piano (letters, numbers, _)")
    ap.add_argument("use", help="when Sonnet should pick it, e.g. 'sad or lonely moment'")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--volume", type=float, default=0.7)
    a = ap.parse_args()

    name = re.sub(r"[^a-z0-9_]+", "_", a.name.lower()).strip("_")
    out = HERE / "sounds" / f"{name}.mp3"
    out.parent.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp())
    src = a.source
    if re.match(r"https?://", src) and not src.lower().split("?")[0].endswith((".mp3", ".wav", ".m4a")):
        print("Downloading audio...")
        r = subprocess.run([sys.executable, "-m", "yt_dlp", "--no-playlist", "-f", "ba/b", "-x", "--audio-format", "mp3",
                            "-o", str(tmp / "dl.%(ext)s"), src])
        if r.returncode:
            sys.exit("Download failed. If it says 'not a bot', add --cookies-from-browser chrome to the yt-dlp step, or download it yourself and pass the file.")
        src = str(next(tmp.glob("dl.*")))
    cut = ["-ss", str(a.start)] + (["-to", str(a.end)] if a.end else [])
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", *cut, "-i", src, "-vn", "-ac", "2", "-ar", "44100", "-b:a", "192k", str(out)])
    if r.returncode or not out.exists():
        sys.exit("Could not convert that audio.")
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout or 0)

    cfg_path = HERE / "sounds.json"
    cfg = json.loads(cfg_path.read_text())
    cfg["sounds"][name] = {"local": True, "use": a.use, "volume": a.volume, "max": round(min(dur, 6.0), 2)}
    cfg_path.write_text(json.dumps(cfg, indent=2))
    print(f"Added '{name}' ({dur:.1f}s) -> sounds/{name}.mp3. Sonnet will use it for: {a.use}")


if __name__ == "__main__":
    main()
