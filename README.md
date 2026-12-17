# Clip SFX Editor

Point it at a folder of Shorts. For every video it:

1. **Cuts it into ~15 s clips.** Each clip opens right on the action, and jump cuts remove the dead space between beats. A 55 s video gives up to 3 clips. Sonnet picks the parts and skips weak endings.
2. **Hook title** at the very top: a hype, over-promising line from Claude Sonnet, in Komika Axis with a black border. If the video already has its own title up there, the new one covers it until it's gone.
3. **Listens first.** It fingerprints the audio to find meme sounds the clipper already used (vine boom, bruh, bell...), plus other loud hits, and doesn't stack sounds on top of them.
4. **Meme sounds where they fit.** It reads the burned-in captions and transcribes the speech, and Sonnet looks at the frames. Sounds go on the moments that deserve one: sus line → bell, fall → metal pipe, roast → emotional damage. Everything else gets no added sound. Add `--dings` for a ding on every other caption.
5. **Background sound** under every clip: the Ocean piano by default, or `--bed let_me_know`. It's set 7 dB under the clip's own sound, so it never covers the real audio.
6. **Like + subscribe end card**, the same on every clip.
7. Puts everything in **edited-clips.zip**, next to your folder, with a `report.csv` listing each clip's parts, title and sounds.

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
- `--bed let_me_know`: a different background sound (any name in `sounds.json`), or `--bed none` for no background
- `--dings`: put a ding on every caption that gets no meme sound
- `--no-ai`: no Sonnet, so even cuts and a generic title (for testing)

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
- Speed is roughly 30–60 seconds per source video on an Apple Silicon Mac, so about 30–50 minutes for 50.
- Sonnet sees about one frame per second (6 to 16 frames) plus the transcript per video, which costs a few cents per video.
