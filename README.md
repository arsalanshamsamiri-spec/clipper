# Clip SFX Editor

Point it at a folder of Shorts. For every video it:

1. **Hook title** at the very top: a hype, over-promising line written by Claude Sonnet, in Komika Axis with a black border. It shows for 1/6 of the clip, and never less than 2.5 seconds.
2. **Listens first.** It fingerprints the audio to find meme sounds the original clipper already added (vine boom, bruh, bell...), plus other loud non-speech hits, and leaves those moments alone.
3. **Sound effects on captions.** It reads the burned-in captions (on-screen text recognition, matched against the speech). For each new caption, Sonnet picks a meme sound if the moment really fits (sus line → bell, fall → metal pipe, roast → emotional damage...). Otherwise that caption gets a **ding**.
4. **Like + subscribe end card**, the same on every video: the pointer taps LIKE, then SUBSCRIBE, with a click, a vine boom and the bell.
5. Puts everything in **edited-clips.zip**, next to your folder, with a `report.csv` showing the title and sounds used for each video.

## Setup (once)

1. Unzip this folder somewhere, e.g. your Documents folder.
2. Open Terminal, type `bash ` (with a space), drag `setup.sh` into the window and press Enter.
3. Paste your Anthropic API key when it asks. Get one at console.anthropic.com → API Keys.

## Run

Double-click **run.command** and pick your clips folder. If macOS blocks it the first time, right-click it → Open.

Or in Terminal:

```bash
cd path/to/clip-sfx-editor
.venv/bin/python editor.py ~/Downloads/clips --limit 3   # try 3 first
.venv/bin/python editor.py ~/Downloads/clips             # then all of them
```

Edited videos go in `clips-edited/`, and the zip goes at `~/Downloads/edited-clips.zip`. If it stops partway, run it again: finished videos are skipped. Add `--redo` to redo them.

**Options:**
- `--limit N`: only the first N videos
- `--whisper medium`: more accurate speech recognition, but slower. The default is `small`.
- `--model claude-sonnet-5-5`: which Claude model to use
- `--no-ai`: no Sonnet, so a generic title and dings only (for testing)

## Sound library

The sounds are listed in `sounds.json` and download from MyInstants the first time you run it. Each sound has a `use` line, which is what Sonnet reads to decide when it fits, plus `volume` and `max` (longest it plays, in seconds). To add a sound, add an entry with its MyInstants file name and when to use it.

Most meme sounds are clips from games, ads or TV. Monetized channels use them all the time, but now and then one can trigger a copyright claim.

## Add your own sounds

Pull a sound straight from a YouTube Short, a TikTok, an MP3 link or a file on your Mac:

```bash
.venv/bin/python add_sound.py "https://www.youtube.com/shorts/q96coAVVRWE" lacy_background "funny replay or hype moment" --start 0 --end 6
```

- `--start` / `--end` keep only that part, in seconds. Use them to grab a stretch where nobody is talking over the background.
- The quoted text tells Sonnet when to use the sound.
- `--volume 0.5` makes it quieter (the default is 0.7).

Added sounds are saved in `sounds/` and marked `"local": true` in `sounds.json`.

## Notes
- The first run downloads the speech model, about 500 MB.
- Speed is roughly 20–40 seconds per Short on an Apple Silicon Mac, so about 20–40 minutes for 50.
- Sonnet sees 6 frames plus the transcript per video, which costs a few cents per video.
