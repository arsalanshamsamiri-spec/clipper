#!/usr/bin/env python3
"""
Clip SFX Editor
Give it a folder of Shorts. For every video it:
  0. cuts it into its best ~15 s clips that open on the action, with jump cuts over dead space (a 55 s video gives up to 3),
  1. puts a hype, over-promising title as high up as possible for max(2.5 s, 1/6 of the clip),
  2. listens for sound effects already in the clip and leaves those spots alone,
  3. adds a meme sound effect on a caption or a visual moment when it really fits (Sonnet decides),
  4. plays a background sound (Ocean piano by default, --bed to change) softly under every clip (it ducks when the video gets loud),
  5. adds a like + subscribe end card (same for every video),
and zips everything into edited-clips.zip.

Usage:  python3 editor.py ~/Downloads/clips
"""
import argparse
import base64
import csv
import difflib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
FONT = HERE / "fonts" / "KomikaAxis.ttf"
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
SR = 16000  # analysis sample rate
FPS = 30

# --------------------------------------------------------------------------- utils


def log(msg=""):
    print(msg, flush=True)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, **kw)


def load_env():
    """Read ANTHROPIC_API_KEY etc. from a .env file next to this script."""
    env = HERE / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def probe(path):
    r = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)], text=True)
    info = json.loads(r.stdout or "{}")
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        raise RuntimeError("no video stream")
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    rot = int(v.get("tags", {}).get("rotate", rot))
    if abs(rot) % 180 == 90:
        w, h = h, w
    dur = float(info.get("format", {}).get("duration") or v.get("duration") or 0)
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    return {"width": w, "height": h, "duration": dur, "has_audio": has_audio}


def decode_audio(path, sr=SR):
    r = run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"])
    return np.frombuffer(r.stdout, dtype=np.float32).copy()


def even(n):
    return max(2, int(n) // 2 * 2)


# --------------------------------------------------------------------------- sound library


def load_library():
    cfg = json.loads((HERE / "sounds.json").read_text())
    folder = HERE / "sounds"
    folder.mkdir(exist_ok=True)

    def ensure(name, entry):
        path = folder / f"{name}.mp3"
        if entry.get("local"):
            return path if path.exists() else None
        if not path.exists() or path.stat().st_size < 1000:
            url = cfg["source"] + entry["file"]
            log(f"  downloading sound: {name}")
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as res:
                path.write_bytes(res.read())
        return path

    lib = {}
    for key, e in cfg["sounds"].items():
        path = ensure(key, e)
        if path is None:
            log(f"  skipping {key}: sounds/{key}.mp3 is missing (add it again with add_sound.py)")
            continue
        lib[key] = {**e, "path": path}
    ding = {**cfg["ding"], "path": ensure("ding", cfg["ding"])}
    endsfx = ensure("like_subscribe_bell", cfg["end_card"])
    bed = None
    if cfg.get("bed", {}).get("sound") in lib:
        key = cfg["bed"]["sound"]
        bed = {"key": key, "path": lib[key]["path"], "under_db": cfg["bed"].get("under_db", 9.0)}
    return lib, ding, endsfx, bed


# --------------------------------------------------------------------------- audio analysis


def mel_filterbank(sr, n_fft, n_mels):
    def hz2mel(f):
        return 2595 * np.log10(1 + f / 700)

    def mel2hz(m):
        return 700 * (10 ** (m / 2595) - 1)

    mels = np.linspace(hz2mel(30), hz2mel(sr / 2), n_mels + 2)
    bins = np.floor((n_fft + 1) * mel2hz(mels) / sr).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for i in range(1, n_mels + 1):
        a, b, c = bins[i - 1], bins[i], bins[i + 1]
        for k in range(a, b):
            fb[i - 1, k] = (k - a) / max(1, b - a)
        for k in range(b, c):
            fb[i - 1, k] = (c - k) / max(1, c - b)
    return fb


N_FFT, HOP, N_MELS = 1024, 256, 64
FB = mel_filterbank(SR, N_FFT, N_MELS)
FRAME_SEC = HOP / SR


def mel_spec(y):
    if len(y) < N_FFT:
        y = np.pad(y, (0, N_FFT - len(y)))
    frames = np.lib.stride_tricks.sliding_window_view(y, N_FFT)[::HOP] * np.hanning(N_FFT).astype(np.float32)
    power = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    return np.log(power @ FB.T + 1e-7).T.astype(np.float32)  # (mels, T)


def trim_silence(y, thresh_db=-40):
    if not len(y):
        return y
    env = np.abs(y)
    peak = env.max() + 1e-9
    idx = np.where(env > peak * 10 ** (thresh_db / 20))[0]
    return y[idx[0]: idx[-1] + 1] if len(idx) else y


# Shazam-style fingerprints: pairs of spectral peaks. Robust when speech or music plays on top.
FP_FAN, FP_DT = 6, 45  # pairs per anchor, max frames between paired peaks (~0.7 s)


def spectral_peaks(y, per_sec=40):
    from scipy.ndimage import maximum_filter

    if len(y) < N_FFT:
        y = np.pad(y, (0, N_FFT - len(y)))
    frames = np.lib.stride_tricks.sliding_window_view(y, N_FFT)[::HOP] * np.hanning(N_FFT).astype(np.float32)
    S = 20 * np.log10(np.abs(np.fft.rfft(frames, axis=1)).T + 1e-6)  # (freq, T)
    S = S[8:400]  # ~125 Hz to ~6 kHz
    local = (S == maximum_filter(S, size=(20, 11))) & (S > np.median(S) + 15)
    f, t = np.nonzero(local)
    if not len(t):
        return []
    keep = max(1, int(per_sec * S.shape[1] * FRAME_SEC))
    order = np.argsort(S[f, t])[::-1][:keep]
    return sorted(zip(t[order].tolist(), f[order].tolist()))


def fp_hashes(peaks):
    out = []
    for i, (t1, f1) in enumerate(peaks):
        n = 0
        for t2, f2 in peaks[i + 1:]:
            dt = t2 - t1
            if dt > FP_DT:
                break
            if dt < 1 or abs(f2 - f1) > 120:
                continue
            out.append(((f1, f2, dt), t1))
            n += 1
            if n >= FP_FAN:
                break
    return out


_TEMPLATES = None


def sfx_templates(lib):
    """Fingerprints of every library sound (to spot ones the clipper already used)."""
    global _TEMPLATES
    if _TEMPLATES is None:
        _TEMPLATES = {}
        for key, e in lib.items():
            y = trim_silence(decode_audio(e["path"]))[: int(SR * 2.0)]
            index = {}
            hs = fp_hashes(spectral_peaks(y))
            for h, t in hs:
                index.setdefault(h, []).append(t)
            if len(hs) >= 20:
                _TEMPLATES[key] = (index, len(hs))
    return _TEMPLATES


def find_known_sfx(audio, templates, min_hits=12, min_ratio=0.06):
    """Which library sounds are already in the clip, and when they start."""
    clip = fp_hashes(spectral_peaks(audio))
    hits = []
    for key, (index, total) in templates.items():
        offsets = {}
        for h, t in clip:
            for t1 in index.get(h, ()):
                off = t - t1
                offsets[off] = offsets.get(off, 0) + 1
        if not offsets:
            continue
        # merge neighbouring offsets (timing jitter of a frame or two)
        for off in sorted(offsets, key=offsets.get, reverse=True)[:5]:
            count = sum(offsets.get(off + d, 0) for d in (-1, 0, 1))
            if count >= min_hits and count / total >= min_ratio:
                hits.append({"time": round(max(0, off) * FRAME_SEC, 2), "sound": key, "score": count})
    # one sound per moment: keep the strongest match within 0.5 s
    hits.sort(key=lambda h: -h["score"])
    final = []
    for h in hits:
        if all(abs(h["time"] - k["time"]) > 0.5 for k in final):
            final.append(h)
    return sorted(final, key=lambda h: h["time"])


def find_transients(y, clip_mel, speech):
    """Loud, sudden non-speech sounds (likely sound effects the clipper already added)."""
    if clip_mel.shape[1] < 10:
        return []
    flux = np.maximum(0, np.diff(clip_mel, axis=1)).sum(axis=0)
    rms = np.sqrt(np.mean(np.lib.stride_tricks.sliding_window_view(np.pad(y, (0, N_FFT)), N_FFT)[::HOP][: len(flux)] ** 2, axis=1) + 1e-12)
    rms_db = 20 * np.log10(rms + 1e-9)
    med, mad = np.median(flux), np.median(np.abs(flux - np.median(flux))) + 1e-6
    loud = np.percentile(rms_db, 75)
    out, last = [], -1e9
    for i in np.where((flux > med + 8 * mad) & (rms_db > loud))[0]:
        t = (i + 1) * FRAME_SEC
        if any(s - 0.08 <= t <= e + 0.08 for s, e in speech):
            continue
        if t - last > 0.5:
            out.append(round(t, 2))
            last = t
    return out


# --------------------------------------------------------------------------- transcription

_WHISPER = None
HALLUCINATIONS = {"thank you for watching", "thanks for watching", "thank you", "thank you so much for watching", "please subscribe",
                  "subscribe to my channel", "like and subscribe", "you", "bye", "thank you very much", "see you next time",
                  "thanks for watching and see you next time", "please like and subscribe"}


def transcribe(audio, model_size):
    global _WHISPER
    if _WHISPER is None:
        from faster_whisper import WhisperModel

        log(f"  loading speech model ({model_size}, first time downloads it)...")
        _WHISPER = WhisperModel(model_size, device="cpu", compute_type="int8")
    if len(audio) < SR * 0.3:
        return []
    segments, _ = _WHISPER.transcribe(audio, word_timestamps=True, vad_filter=False, condition_on_previous_text=False, language=os.environ.get("CLIP_LANGUAGE", "en"))
    words = []
    for seg in segments:
        said = re.sub(r"[^a-z ]+", "", seg.text.lower()).strip()
        if said in HALLUCINATIONS or (seg.no_speech_prob > 0.6 and seg.avg_logprob < -0.7):
            continue  # Whisper makes these up on music / crowd noise
        for w in seg.words or []:
            txt = w.word.strip()
            if txt:
                words.append({"w": txt, "s": round(w.start, 2), "e": round(w.end, 2)})
    return words


# --------------------------------------------------------------------------- caption detection (OCR)

_OCR = None


def ocr_frame(img):
    """Return [(text, conf, top, height)] with top/height as fractions of the frame."""
    global _OCR
    if _OCR is None:
        if sys.platform == "darwin":
            try:
                from ocrmac import ocrmac  # Apple Vision, fast and accurate

                _OCR = ("mac", ocrmac)
            except ImportError:
                pass
        if _OCR is None:
            from rapidocr_onnxruntime import RapidOCR

            _OCR = ("rapid", RapidOCR())
    kind, eng = _OCR
    out = []
    if kind == "mac":
        try:
            for text, conf, (x, y, w, h) in eng.OCR(img, recognition_level="fast").recognize():
                out.append((text, float(conf), 1 - y - h, h))  # Vision boxes start bottom-left
            return out
        except Exception as err:
            log(f"  Apple OCR failed ({err}); switching to RapidOCR")
            from rapidocr_onnxruntime import RapidOCR

            _OCR = ("rapid", RapidOCR())
            kind, eng = _OCR
    if kind == "rapid":
        H = img.height
        res, _ = eng(np.asarray(img))
        for box, text, conf in res or []:
            ys = [p[1] for p in box]
            out.append((text, float(conf), min(ys) / H, (max(ys) - min(ys)) / H))
    return out


def norm_tokens(s):
    return [t for t in re.sub(r"[^a-z0-9' ]+", " ", s.lower()).split() if t]


def caption_events(path, info, words, fps=4):
    """When does a new burned-in caption appear?
    Pass 1 finds where this video's captions sit (text that matches the speech); pass 2 takes every text in
    that band at that size, so signs, shirt prints and logos elsewhere are ignored, and captions whose words the
    speech model missed still count."""
    w = 540
    h = even(info["height"] * w / info["width"])
    r = run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"fps={fps},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
    frames = np.frombuffer(r.stdout, np.uint8)
    n = len(frames) // (w * h * 3)
    frames = frames[: n * w * h * 3].reshape(n, h, w, 3)
    vocab = {t for x in words for t in norm_tokens(x["w"])}

    def speech_match(text):
        toks = [t for t in norm_tokens(text) if len(t) > 1]
        if not toks:
            return 0.0
        return sum(1 for t in toks if t in vocab or difflib.get_close_matches(t, vocab, 1, 0.8)) / len(toks)

    ocr, tops = [], []
    for i in range(n):
        all_items = [it for it in ocr_frame(Image.fromarray(frames[i])) if it[1] >= 0.3 and it[3] >= 0.012]
        tops.append([it for it in all_items if it[2] < 0.3])
        ocr.append([it for it in all_items if 0.12 < it[2] < 0.92])
    top_text = find_top_text(tops, fps)
    if not vocab:
        return [], top_text  # no speech means no captions to sync to; big text is a logo or a title, not a caption
    # pass 1: where do speech-matching texts sit?
    anchors = [(it[2] + it[3] / 2, it[3]) for items in ocr for it in items if speech_match(it[0]) >= 0.99 and len(norm_tokens(it[0])) <= 6]
    if len(anchors) < 3:
        return [], top_text
    cy = float(np.median([a for a, _ in anchors]))
    ch = float(np.median([b for _, b in anchors]))

    def in_band(it):
        return abs(it[2] + it[3] / 2 - cy) <= max(0.06, ch * 2.5) and 0.6 * ch <= it[3] <= 1.7 * ch and len(norm_tokens(it[0])) <= 7

    def similar(a, b):
        return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio() >= 0.7

    seen = []
    for i, items in enumerate(ocr):
        cap = " ".join(it[0] for it in sorted((it for it in items if in_band(it)), key=lambda it: it[2])).strip()
        if cap and any(len(t) > 1 or t.isdigit() for t in norm_tokens(cap)):
            seen.append((i / fps, cap))

    events = []
    for k, (t, cap) in enumerate(seen):
        recent = [c for tt, c in seen[max(0, k - 3):k] if t - tt <= 1.0]
        if any(similar(cap, c) for c in recent):
            continue  # same caption still on screen (or an OCR misread of it)
        first = (norm_tokens(cap) or [""])[0]
        near = [x for x in words if t - 0.4 <= x["s"] <= t + 0.1]
        match = next((x for x in near if first and first in norm_tokens(x["w"])), None)
        events.append({"time": round(match["s"] if match else max(0.0, t - 0.12), 2), "text": cap})
    if len(seen) > 6 and len(events) <= 2 and all(similar(c, seen[0][1]) for _, c in seen):
        return [], top_text  # one text the whole time: a watermark, not captions
    return events, top_text


def find_top_text(tops, fps):
    """The source's own opening title near the top: text that is there from the first second and stays put.
    Returns how far down it reaches and when it disappears (signs that come and go are ignored)."""
    runs = {}
    for i, items in enumerate(tops):
        for it in items:
            key = " ".join(norm_tokens(it[0]))
            if len(key) >= 4:
                runs.setdefault(key, []).append((i / fps, it[2] + it[3]))
    best = None
    for key, hits in runs.items():
        hits.sort()
        if hits[0][0] > 1.0:
            continue  # not there at the start: a sign in the shot
        end, bottom = hits[0][0], hits[0][1]
        for t, b in hits[1:]:
            if t - end > 0.6:
                break  # gone: the title is over
            end, bottom = t, max(bottom, b)
        if end - hits[0][0] < 0.9 or bottom > 0.3:
            continue
        until = end + 1 / fps
        best = {"until": until, "bottom": bottom} if best is None else {"until": max(best["until"], until), "bottom": max(best["bottom"], bottom)}
    return best


def transcript_events(words):
    """Fallback when no burned-in captions are found: phrase starts from the speech."""
    events, group = [], []
    for x in words:
        if group and (x["s"] - group[-1]["e"] > 0.3 or len(group) >= 3):
            events.append({"time": group[0]["s"], "text": " ".join(g["w"] for g in group)})
            group = []
        group.append(x)
    if group:
        events.append({"time": group[0]["s"], "text": " ".join(g["w"] for g in group)})
    return events


# --------------------------------------------------------------------------- Sonnet

CLIP_MIN, CLIP_TARGET, CLIP_MAX = 13.0, 15.0, 16.0
USE_DINGS = False  # --dings turns the ding-on-every-caption back on
MAIN_GAIN = 1.25  # the clip's own audio, about +2 dB, so the piano and sound effects sit further behind it


def max_clips(dur):
    """How many ~15 s clips a source can give: 55 s -> up to 3."""
    if dur <= CLIP_MAX + 3:
        return 1
    return max(1, min(4, int(dur // 15)))


def frames_for_ai(path, dur):
    count = int(min(16, max(6, round(dur))))  # about 1 frame a second, 6 to 16 frames
    imgs = []
    for k in range(count):
        t = dur * (k + 0.5) / count
        r = run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1", "-vf", "scale=360:-2", "-f", "image2", "-c:v", "mjpeg", "-q:v", "5", "-"])
        if r.stdout:
            imgs.append((round(t, 1), base64.b64encode(r.stdout).decode()))
    return imgs


PLAN_TOOL = {
    "name": "edit_plan",
    "description": "Which parts of the source become Shorts, and how each one is edited.",
    "input_schema": {
        "type": "object",
        "properties": {
            "clips": {
                "type": "array",
                "description": "The best ~15 second clips from the source, in time order, not overlapping.",
                "items": {
                    "type": "object",
                    "properties": {
                        "parts": {
                            "type": "array",
                            "description": "The pieces of the source this clip keeps, in order (source seconds). Jump cuts between them remove dead space. Together about 15 s (13-16).",
                            "items": {"type": "object", "properties": {"start": {"type": "number"}, "end": {"type": "number"}}, "required": ["start", "end"]},
                        },
                        "why": {"type": "string", "description": "one line: why this part is engaging"},
                        "title": {"type": "string", "description": "Hook title at the top. 3-7 words, ALL CAPS, no emojis, no hashtags."},
                        "title_color": {"type": "string", "enum": ["#FFFFFF", "#FFE600", "#2BFF5A", "#FF2D2D", "#2DE2FF"]},
                        "existing_top_text": {"type": "boolean", "description": "True if the source already has its own text in the top 20% of the frame."},
                        "captions": {
                            "type": "array",
                            "description": "One entry per caption event id that falls inside this clip.",
                            "items": {"type": "object", "properties": {"id": {"type": "integer"}, "sfx": {"type": "string"}}, "required": ["id", "sfx"]},
                        },
                        "moments": {
                            "type": "array",
                            "description": "Meme sounds for visual moments (source seconds). Main tool when there are no captions; otherwise at most 2.",
                            "items": {"type": "object", "properties": {"time": {"type": "number"}, "sfx": {"type": "string"}}, "required": ["time", "sfx"]},
                        },
                    },
                    "required": ["parts", "why", "title", "title_color", "existing_top_text", "captions", "moments"],
                },
            }
        },
        "required": ["clips"],
    },
}

SYSTEM = """You edit viral streamer / IRL clips for YouTube Shorts and TikTok, like the biggest clipping channels.
You get frames from the source (with times), the transcript with times, every caption event (when a new burned-in
caption pops on screen), sound effects the clipper ALREADY put in, other loud sounds already in the audio, and a
library of meme sound effects. A soft piano bed plays under every clip automatically; you don't place it.

1. CLIPS: make up to `max_clips` clips of about 15 seconds (13-16), only from genuinely engaging material.
   - HOOK IMMEDIATELY: the first frame of a clip is already the action (the lick, the slap, the line that starts the
     chaos). No walking up, no setup, no intro.
   - JUMP CUTS: a clip is a list of `parts`. Cut out dead space inside it: after a beat lands keep a short moment
     (about 0.5 s) of reaction, then cut straight to the next beat. Example: end of the lick, half a second, cut to the wipe.
   - End right after the payoff or the best reaction. Drop weak endings, even if that means fewer clips.
   - Parts are in source order and clips never overlap. A source shorter than 13 s stays one clip (still cut dead space).
2. TITLE (one per clip): a super engaging, over-promising hook that says what is ABOUT to happen
   (e.g. "HE DID NOT EXPECT THIS", "HE HACKED THE WALMART INTERCOM"), not a dry description.
   3-7 words, ALL CAPS, no emojis, no hashtags. Hype it up, but it must match what happens in that clip.
3. CAPTIONS: for each caption event inside the clip pick exactly one "sfx":
   - a library key ONLY when the moment clearly fits that sound's "use" (sus line -> taco_bell_bong or among_us_sus,
     a fall -> metal_pipe, a roast -> emotional_damage, a dumb move -> bruh, rizz -> rizz, shock -> vine_boom...).
     About one meme sound every 3-5 seconds at most, never the same one more than twice in a clip.
   - "none" when no meme sound clearly fits. This is the normal choice: most captions get no sound.
     Also "none" if the event is within 0.7 s of a sound that is already in the clip.
   Caption ids and moment times are in SOURCE seconds; only events inside your parts are used.
4. MOMENTS: meme sounds timed to what you SEE (someone gets touched, slapped, falls, reacts, turns to the camera).
   If the clip has no caption events, this is how it gets its sounds: 2-4 well-timed meme sounds. Time each one to the
   exact moment in the frames. Don't put one on top of a loud sound that is already there.
Return the plan with the edit_plan tool."""


def plan_with_sonnet(client, model, path, info, words, events, existing, transients, lib):
    payload = {
        "duration": round(info["duration"], 2),
        "max_clips": max_clips(info["duration"]),
        "transcript": [[x["w"], x["s"]] for x in words],
        "caption_events": [{"id": i, "time": e["time"], "text": e["text"]} for i, e in enumerate(events)],
        "sound_effects_already_in_clip": existing,
        "other_loud_sounds_already_in_clip": transients,
        "library": {k: v["use"] for k, v in lib.items()},
    }
    content = []
    for t, b64 in frames_for_ai(path, info["duration"]):
        content.append({"type": "text", "text": f"Frame at {t}s:"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}})
    content.append({"type": "text", "text": json.dumps(payload)})
    for attempt in range(4):
        try:
            msg = client.messages.create(
                model=model,
                max_tokens=3000,
                system=SYSTEM,
                tools=[PLAN_TOOL],
                tool_choice={"type": "tool", "name": "edit_plan"},
                messages=[{"role": "user", "content": content}],
            )
            return next(b for b in msg.content if b.type == "tool_use").input
        except Exception as err:  # rate limits, overload
            if attempt == 3:
                raise
            wait = 5 * (attempt + 1)
            log(f"  Sonnet error ({err.__class__.__name__}), retrying in {wait}s")
            time.sleep(wait)


def fallback_plan(info, events):
    """No AI: even ~15 s pieces, generic title, dings."""
    d = info["duration"]
    n = max_clips(d)
    clips = []
    for k in range(n):
        st = k * (d / n)
        en = min(d, st + CLIP_TARGET)
        clips.append({"parts": [{"start": st, "end": en}], "why": "auto", "title": "WAIT FOR IT...", "title_color": "#FFE600", "existing_top_text": False,
                      "captions": [], "moments": []})
    return {"clips": clips}


def clean_clips(plan, duration):
    """Parts in order, inside the source, merged when touching; total 13-16 s; clips never overlap."""
    out, used_until = [], 0.0
    for c in plan.get("clips", []):
        raw = c.get("parts") or [{"start": c.get("start", 0), "end": c.get("end", duration)}]
        parts = []
        for p in sorted(raw, key=lambda p: float(p["start"])):
            st, en = max(0.0, float(p["start"])), min(duration, float(p["end"]))
            st = max(st, used_until, parts[-1][1] if parts else 0.0)
            if en - st < 0.3:
                continue
            if parts and st - parts[-1][1] < 0.15:  # basically continuous: merge
                parts[-1][1] = en
            else:
                parts.append([st, en])
        if not parts:
            continue
        total = sum(e - s for s, e in parts)
        while total > CLIP_MAX + 0.01 and parts:  # too long: trim from the end
            cut = min(total - CLIP_MAX, parts[-1][1] - parts[-1][0])
            parts[-1][1] -= cut
            total -= cut
            if parts[-1][1] - parts[-1][0] < 0.3:
                total -= parts[-1][1] - parts[-1][0]
                parts.pop()
        need = min(CLIP_MIN, duration - parts[0][0])
        if total < need:  # too short: let the last part run on
            parts[-1][1] = min(duration, parts[-1][1] + (need - total))
            total = sum(e - s for s, e in parts)
        if total < min(CLIP_MIN, duration) * 0.6:
            continue
        used_until = parts[-1][1]
        out.append({**c, "parts": [[round(s, 2), round(e, 2)] for s, e in parts], "start": round(parts[0][0], 2), "end": round(parts[-1][1], 2),
                    "length": round(total, 2)})
    return out[: max_clips(duration)]


def to_clip_time(clip, t):
    """Source seconds -> seconds in the cut clip (None if that moment was cut out)."""
    acc = 0.0
    for s, e in clip["parts"]:
        if s <= t < e:
            return acc + (t - s)
        acc += e - s
    return None


# --------------------------------------------------------------------------- deciding the final sound list


def sound_len(path, _cache={}):
    if path not in _cache:
        r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], text=True)
        _cache[path] = float(r.stdout.strip() or 1)
    return _cache[path]


def build_cues(clip, events, existing, transients, lib, ding):
    """Timed sounds for one clip (clip time), enforcing the rules whatever the model said."""
    length = clip["length"]
    busy = []
    for h in existing:
        t = to_clip_time(clip, h["time"])
        if t is not None:
            busy.append((t - 0.7, t + 0.7))
    for x in transients:
        t = to_clip_time(clip, x)
        if t is not None:
            busy.append((t - 0.35, t + 0.35))

    def free(t):
        return not any(a <= t <= b for a, b in busy)

    by_id = {c["id"]: c["sfx"] for c in clip.get("captions", [])}
    wanted = []
    for i, e in enumerate(events):
        t = to_clip_time(clip, e["time"])
        if t is not None:
            wanted.append((t, by_id.get(i, "ding")))
    for m in clip.get("moments", [])[:4]:
        t = to_clip_time(clip, float(m["time"]))
        if t is not None:
            wanted.append((t, m["sfx"]))
    wanted.sort()

    cues, used, meme_until, last_ding, last_meme = [], {}, -1.0, -9.0, -9.0
    for t, key in wanted:
        if t < 0 or t > length - 0.2 or key == "none" or not free(t):
            continue
        if key in lib and used.get(key, 0) < 2 and t - last_meme >= 1.2:
            e = lib[key]
            dur = min(sound_len(e["path"]), e.get("max", 3.0))
            cues.append({"time": round(t, 2), "sfx": key, "path": e["path"], "volume": e.get("volume", 0.8), "max": dur})
            used[key] = used.get(key, 0) + 1
            meme_until, last_meme = t + min(dur, 1.5), t
            continue
        if key in lib or not USE_DINGS:
            continue  # no dings (unless --dings), and a meme sound that broke the rules is just skipped
        if t < meme_until or t - last_ding < 0.45:
            continue
        cues.append({"time": round(t, 2), "sfx": "ding", "path": ding["path"], "volume": ding.get("volume", 0.6), "max": ding.get("max", 0.9)})
        last_ding = t
    return cues


# --------------------------------------------------------------------------- graphics


def title_duration(d):
    return min(d, max(2.5, d / 6))


def wrap(draw, text, font, max_w):
    lines, line = [], ""
    for word in text.split():
        test = f"{line} {word}".strip()
        if line and draw.textlength(test, font=font) > max_w:
            lines.append(line)
            line = word
        else:
            line = test
    if line:
        lines.append(line)
    return lines


def render_title(text, color, W, H, band, out, band_to=0.0):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    size = int(W * 0.078)
    while True:
        font = ImageFont.truetype(str(FONT), size)
        lines = wrap(d, text, font, W * 0.9)
        if len(lines) <= 3 or size < W * 0.05:
            break
        size = int(size * 0.9)
    stroke = max(2, round(size * 0.085))
    line_h = int(size * 1.15)
    top = int(H * 0.045)  # as high as possible while clear of the app's top bar
    if band:
        block_bottom = top + line_h * len(lines) + int(size * 0.35)
        bottom = max(block_bottom, int((band_to + 0.015) * H))
        d.rectangle([0, 0, W, bottom], fill=(0, 0, 0, 255))
        top += max(0, (bottom - block_bottom) // 2)  # center our title in the band
    shadow = max(2, round(size * 0.05))
    for i, line in enumerate(lines):
        y = top + i * line_h
        d.text((W / 2 + shadow, y + shadow), line, font=font, fill=(0, 0, 0, 140), anchor="ma", stroke_width=stroke, stroke_fill=(0, 0, 0, 140))
        d.text((W / 2, y), line, font=font, fill=color, anchor="ma", stroke_width=stroke, stroke_fill="#000000")
    img.save(out)


def make_end_card(endsfx, vine_boom, out, W=1080, H=1920, dur=3.0):
    """Like + subscribe end card, rendered once and reused for every video."""
    if out.exists():
        return out
    tmp = Path(tempfile.mkdtemp())
    big = ImageFont.truetype(str(FONT), int(W * 0.085))
    btn = ImageFont.truetype(str(FONT), int(W * 0.06))
    click_like, click_sub = 0.45, 1.05
    n = int(dur * FPS)
    for f in range(n):
        t = f / FPS
        img = Image.new("RGB", (W, H), (12, 12, 16))
        d = ImageDraw.Draw(img)
        pop = min(1.0, t / 0.25)
        y0 = int(H * 0.34)
        d.text((W / 2, y0 - (1 - pop) * 60), "ENJOYED IT?", font=big, fill="#FFFFFF", anchor="mm", stroke_width=6, stroke_fill="#000")
        # LIKE button
        liked = t >= click_like
        s = 1.12 if click_like <= t < click_like + 0.12 else 1.0
        bw, bh = int(W * 0.62 * s), int(H * 0.085 * s)
        cy = int(H * 0.47)
        d.rounded_rectangle([W / 2 - bw / 2, cy - bh / 2, W / 2 + bw / 2, cy + bh / 2], radius=bh // 2, fill="#2DE2FF" if liked else "#FFFFFF")
        d.text((W / 2, cy), "LIKED!" if liked else "LIKE", font=btn, fill="#000000", anchor="mm")
        # SUBSCRIBE button
        subbed = t >= click_sub
        s = 1.15 if click_sub <= t < click_sub + 0.12 else 1.0
        bw, bh = int(W * 0.72 * s), int(H * 0.095 * s)
        cy = int(H * 0.6)
        d.rounded_rectangle([W / 2 - bw / 2, cy - bh / 2, W / 2 + bw / 2, cy + bh / 2], radius=bh // 2, fill="#3A3A44" if subbed else "#FF0033")
        d.text((W / 2, cy), "SUBSCRIBED" if subbed else "SUBSCRIBE", font=btn, fill="#FFFFFF", anchor="mm")
        # pointer that taps LIKE, then SUBSCRIBE
        like_xy, sub_xy, start_xy = (W * 0.62, H * 0.47), (W * 0.66, H * 0.6), (W * 0.85, H * 0.8)
        if t < click_like + 0.2:
            k, a_xy, b_xy = min(1.0, t / click_like), start_xy, like_xy
        else:
            k, a_xy, b_xy = min(1.0, (t - click_like - 0.2) / (click_sub - click_like - 0.2)), like_xy, sub_xy
        px, py = a_xy[0] + (b_xy[0] - a_xy[0]) * k, a_xy[1] + (b_xy[1] - a_xy[1]) * k
        r = int(W * 0.035)
        d.ellipse([px - r, py - r, px + r, py + r], fill=(255, 255, 255, 220), outline="#000", width=4)
        img.save(tmp / f"f{f:04d}.png")
    # sounds: like click, subscribe click + vine boom, then the bell
    lc, sc = int(click_like * 1000), int(click_sub * 1000)
    af = (
        f"[1:a]atrim=0.85:1.20,asetpts=PTS-STARTPTS,adelay={lc}|{lc}[a1];"
        f"[1:a]atrim=2.15:2.35,asetpts=PTS-STARTPTS,adelay={sc}|{sc}[a2];"
        f"[1:a]atrim=3.45:5.10,asetpts=PTS-STARTPTS,volume=0.6,adelay={sc + 250}|{sc + 250}[a3];"
        f"[2:a]volume=0.9,adelay={sc}|{sc}[a4];"
        f"[a1][a2][a3][a4]amix=inputs=4:normalize=0,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,apad,atrim=0:{dur}[a]"
    )
    r = run(["ffmpeg", "-v", "error", "-y", "-framerate", str(FPS), "-i", str(tmp / "f%04d.png"), "-i", str(endsfx), "-i", str(vine_boom),
             "-filter_complex", af, "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-t", str(dur), str(out)], text=True)
    shutil.rmtree(tmp, ignore_errors=True)
    if r.returncode:
        raise RuntimeError("end card failed: " + r.stderr[-800:])
    return out


# --------------------------------------------------------------------------- render


def loudness_db(y):
    """Average loudness of the louder half of the audio (ignores silent gaps)."""
    if not len(y):
        return -30.0
    w = int(SR * 0.4)
    blocks = [np.sqrt(np.mean(y[i:i + w] ** 2)) for i in range(0, len(y) - w + 1, w)] or [np.sqrt(np.mean(y ** 2))]
    top = sorted(blocks)[len(blocks) // 2:]
    return float(20 * np.log10(np.mean(top) + 1e-9))


def bed_gain(bed, src_db):
    """Piano sits `under_db` below the clip's own loudness: always audible, never on top."""
    if bed.get("level_db") is None:
        bed["level_db"] = loudness_db(decode_audio(bed["path"]))
    target = (src_db if src_db is not None else -18.0) - bed.get("under_db", 9.0)
    target = min(target, -20.0)  # never louder than this, even on a loud clip
    return float(np.clip(10 ** ((target - bed["level_db"]) / 20), 0.03, 1.0))


def render(path, info, clip, cues, end_card, bed, out, work):
    W = even(min(info["width"], 1080))
    H = even(info["height"] * W / info["width"])
    D = clip["length"]
    td = title_duration(D)
    old_title = info.get("top_text")
    band_to = 0.0
    if old_title:
        until = to_clip_time(clip, old_title["until"])
        if until is None:  # the old title ends inside a cut: it is gone from the first kept frame after that
            until = sum(pe - ps for ps, pe in clip["parts"] if ps < old_title["until"])
        if until > 0.05:
            td = min(D, max(td, until + 0.2))
            band_to = old_title["bottom"]
    title_png = work / "title.png"
    render_title(clip["title"].upper(), clip.get("title_color", "#FFFFFF"), W, H, bool(band_to) or clip.get("existing_top_text", False), title_png, band_to)

    args = ["ffmpeg", "-v", "error", "-y", "-i", str(path),
            "-loop", "1", "-framerate", str(FPS), "-t", f"{td:.2f}", "-i", str(title_png),
            "-i", str(end_card)]
    first_cue = 3
    if bed:
        args += ["-stream_loop", "-1", "-i", str(bed["path"])]
        first_cue = 4
    for c in cues:
        args += ["-i", str(c["path"])]
    fit = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS},format=yuv420p"
    fmt = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
    # jump cuts: keep only the parts, back to back (tiny audio fades so the cuts don't click)
    fc, cat = [], ""
    for i, (ps, pe) in enumerate(clip["parts"]):
        fc.append(f"[0:v]trim={ps:.3f}:{pe:.3f},setpts=PTS-STARTPTS[pv{i}]")
        if info["has_audio"]:
            fc.append(f"[0:a]atrim={ps:.3f}:{pe:.3f},asetpts=PTS-STARTPTS,afade=t=in:d=0.012,afade=t=out:st={max(0, pe - ps - 0.015):.3f}:d=0.015[pa{i}]")
        else:
            fc.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{pe - ps:.3f}[pa{i}]")
        cat += f"[pv{i}][pa{i}]"
    fc.append(f"{cat}concat=n={len(clip['parts'])}:v=1:a=1[cutv][cuta]")
    fc += [
        f"[cutv]{fit},setpts=PTS-STARTPTS[base]",
        f"[1:v]format=rgba,{'' if (band_to or clip.get('existing_top_text')) else 'fade=t=in:st=0:d=0.12:alpha=1,'}fade=t=out:st={max(0, td - 0.25):.2f}:d=0.25:alpha=1[ttl]",
        "[base][ttl]overlay=0:0:eof_action=pass:format=auto,format=yuv420p[v0]",
        f"[cuta]{fmt},apad,atrim=0:{D:.3f},asetpts=PTS-STARTPTS,volume={MAIN_GAIN}[orig]",  # clip's own sound a bit louder
    ]
    mix = []
    if bed:
        # piano under the whole clip; it ducks when the video gets loud so the real sound stays on top
        fc.append("[orig]asplit=2[orig1][key]")
        gain = bed_gain(bed, clip.get("src_db"))
        fc.append(f"[3:a]{fmt},atrim=0:{D:.3f},asetpts=PTS-STARTPTS,volume={gain:.3f},"
                  f"afade=t=in:st=0:d=0.4,afade=t=out:st={max(0, D - 0.6):.2f}:d=0.6[bedraw]")
        # dips only for real peaks (a slap, a shout), not for steady crowd noise
        fc.append("[bedraw][key]sidechaincompress=threshold=0.25:ratio=3:attack=10:release=400:makeup=1[bed]")
        mix += ["[orig1]", "[bed]"]
    else:
        mix.append("[orig]")
    for i, c in enumerate(cues):
        ms = int(c["time"] * 1000)
        fc.append(f"[{first_cue + i}:a]{fmt},silenceremove=start_periods=1:start_threshold=-45dB,asetpts=PTS-STARTPTS,"
                  f"atrim=0:{c['max']:.2f},afade=t=out:st={max(0, c['max'] - 0.12):.2f}:d=0.12,volume={c['volume']},adelay={ms}|{ms}[s{i}]")
        mix.append(f"[s{i}]")
    fc.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first,alimiter=limit=0.95,atrim=0:{D:.3f}[a0]")
    fc.append(f"[2:v]{fit}[v1]")
    fc.append(f"[2:a]{fmt}[a1]")
    fc.append("[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
    args += ["-filter_complex", ";".join(fc), "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    r = run(args, text=True)
    if r.returncode:
        raise RuntimeError("render failed: " + r.stderr[-1200:])


# --------------------------------------------------------------------------- main


def analyze(path, whisper, templates):
    info = probe(path)
    audio = decode_audio(path) if info["has_audio"] else np.zeros(0, np.float32)
    words = transcribe(audio, whisper) if len(audio) else []
    speech = [(x["s"], x["e"]) for x in words]
    mel = mel_spec(audio) if len(audio) else np.zeros((N_MELS, 0), np.float32)
    existing = find_known_sfx(audio, templates) if len(audio) else []
    transients = find_transients(audio, mel, speech) if mel.shape[1] else []
    events, top_text = caption_events(path, info, words)
    info["top_text"] = top_text
    source = "on-screen captions"
    if len(events) < 2 and len(words) >= 4:
        events, source = transcript_events(words), "speech (no captions read)"
    return info, words, events, existing, transients, source


def main():
    load_env()
    ap = argparse.ArgumentParser(description="Cut every Short in a folder into its best ~15 s clips (jump cuts, instant hook), add a hook title, meme sounds / dings, a piano bed and a like+subscribe end card.")
    ap.add_argument("folder", help="folder with your clips")
    ap.add_argument("--out", help="where to put edited-clips.zip (default: next to the folder)")
    ap.add_argument("--model", default=os.environ.get("CLIP_MODEL", "claude-sonnet-5-5"), help="Claude model (default claude-sonnet-5-5)")
    ap.add_argument("--whisper", default="small", help="speech model size: base, small, medium (default small)")
    ap.add_argument("--no-ai", action="store_true", help="skip Sonnet: even cuts, generic title, dings only (for testing)")
    ap.add_argument("--redo", action="store_true", help="re-edit videos that were already done")
    ap.add_argument("--limit", type=int, help="only do the first N videos (try a few first)")
    ap.add_argument("--analyze", action="store_true", help="only analyze: write <name>.analysis.json and a timed frame grid <name>.frames.jpg per video into the output folder (for planning without the API)")
    ap.add_argument("--plan", help="JSON file {video file name: edit plan} to render instead of asking Sonnet (same shape as the edit_plan tool; \"clips\": [] skips a video)")
    ap.add_argument("--dings", action="store_true", help="also put a ding on every caption that gets no meme sound")
    ap.add_argument("--bed", help="background sound under every clip, e.g. ocean_piano or let_me_know; 'none' for no background")
    a = ap.parse_args()

    global USE_DINGS
    USE_DINGS = a.dings
    folder = Path(a.folder).expanduser().resolve()
    videos = sorted(p for p in folder.iterdir() if p.suffix.lower() in VIDEO_EXT and not p.name.startswith("."))
    if a.limit:
        videos = videos[: a.limit]
    if not videos:
        sys.exit(f"No videos found in {folder}")
    out_dir = folder.parent / f"{folder.name}-edited"
    out_dir.mkdir(exist_ok=True)
    zip_path = Path(a.out).expanduser() if a.out else folder.parent / "edited-clips.zip"

    plans = json.loads(Path(a.plan).expanduser().read_text()) if a.plan else None
    client = None
    if not a.no_ai and not a.analyze and plans is None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            sys.exit("Missing ANTHROPIC_API_KEY. Run setup.sh again, or add it to the .env file. (Or use --no-ai to test.)")
        import anthropic

        client = anthropic.Anthropic()

    log(f"Found {len(videos)} videos in {folder}")
    lib, ding, endsfx, bed = load_library()
    if a.bed:
        if a.bed.lower() == "none":
            bed = None
        elif a.bed in lib:
            bed = {"key": a.bed, "path": lib[a.bed]["path"], "under_db": (bed or {}).get("under_db", 7.0)}
        else:
            sys.exit(f"--bed: no sound called {a.bed} in sounds.json")
    sfx_lib = {k: v for k, v in lib.items() if not bed or k != bed["key"]}  # the bed plays anyway; don't offer it as a hit
    templates = sfx_templates(lib)
    end_card = make_end_card(endsfx, lib["vine_boom"]["path"], HERE / "sounds" / "end_card.mp4")

    report = []
    started = time.time()
    for n, path in enumerate(videos, 1):
        log(f"\n[{n}/{len(videos)}] {path.name}")
        if list(out_dir.glob(f"{glob_escape(path.stem)}_*.mp4")) and not a.redo:
            log("  already done, skipping (use --redo to redo)")
            continue
        try:
            info, words, events, existing, transients, source = analyze(path, a.whisper, templates)
            log(f"  {info['duration']:.1f}s, {len(words)} words, {len(events)} caption events from {source}, "
                f"{len(existing)} known SFX already in ({', '.join(h['sound'] for h in existing) or 'none'}), {len(transients)} other loud sounds")
            if a.analyze:
                write_analysis(path, out_dir, info, words, events, existing, transients, sfx_lib)
                log(f"  analysis saved: {path.stem}.analysis.json + {path.stem}.frames.jpg")
                continue
            if plans is not None:
                plan = plans.get(path.name)
                if plan is None:
                    log("  no plan for this video in --plan, skipping")
                    continue
                if not plan.get("clips"):
                    log(f"  skipped by plan: {plan.get('why', 'no postable clip')}")
                    report.append({"video": path.name, "clip": "", "from": "", "to": "", "parts": "", "title": "SKIPPED", "why": plan.get("why", ""), "dings": 0, "meme_sfx": "", "already_had": ""})
                    continue
            elif a.no_ai:
                plan = fallback_plan(info, events)
            else:
                plan = plan_with_sonnet(client, a.model, path, info, words, events, existing, transients, sfx_lib)
            clips = clean_clips(plan, info["duration"])
            if not clips:
                raise RuntimeError("no usable clips in the plan")
            for k, clip in enumerate(clips, 1):
                work = Path(tempfile.mkdtemp(prefix="clipsfx-"))
                try:
                    if bed:
                        full = decode_audio(path) if info["has_audio"] else np.zeros(0, np.float32)
                        seg = np.concatenate([full[int(ps * SR):int(pe * SR)] for ps, pe in clip["parts"]]) if len(full) else full
                        clip["src_db"] = loudness_db(seg) if len(seg) else None
                    cues = build_cues(clip, events, existing, transients, sfx_lib, ding)
                    memes = [f"{c['sfx']}@{c['time']}s" for c in cues if c["sfx"] != "ding"]  # dings only with --dings
                    out = out_dir / f"{path.stem}_{k}.mp4"
                    cuts = " + ".join(f"{ps:.1f}-{pe:.1f}" for ps, pe in clip["parts"])
                    log(f"  clip {k}: {cuts}s ({clip['length']:.1f}s)  \"{clip['title']}\"  |  "
                        f"{len(cues) - len(memes)} dings, meme SFX: {', '.join(memes) or 'none'}")
                    render(path, info, clip, cues, end_card, bed, out, work)
                    report.append({"video": path.name, "clip": out.name, "from": clip["start"], "to": clip["end"], "parts": cuts, "title": clip["title"],
                                   "why": clip.get("why", ""), "dings": len(cues) - len(memes), "meme_sfx": " ".join(memes),
                                   "already_had": " ".join(f"{h['sound']}@{h['time']}s" for h in existing)})
                finally:
                    shutil.rmtree(work, ignore_errors=True)
        except Exception as err:
            log(f"  FAILED: {err}")
            report.append({"video": path.name, "clip": "", "from": "", "to": "", "parts": "", "title": "FAILED", "why": str(err)[:200], "dings": 0, "meme_sfx": "", "already_had": ""})

    fields = ["video", "clip", "from", "to", "parts", "title", "why", "dings", "meme_sfx", "already_had"]
    with open(out_dir / "report.csv", "w", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=fields)
        wr.writeheader()
        wr.writerows(report)
    if a.analyze:
        log(f"\nAnalysis written to {out_dir}")
        return
    edited = sorted(out_dir.glob("*.mp4"))
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as z:
        for p in edited:
            z.write(p, f"edited-clips/{p.name}")
        z.write(out_dir / "report.csv", "edited-clips/report.csv")
    log(f"\nDone in {(time.time() - started) / 60:.1f} min. {len(edited)} edited clips zipped to:\n  {zip_path}")


def write_analysis(path, out_dir, info, words, events, existing, transients, lib):
    """Everything a planner needs, without the API: data JSON + a timed frame grid (2 frames/s)."""
    data = {
        "video": path.name, "duration": round(info["duration"], 2), "max_clips": max_clips(info["duration"]),
        "old_title_at_top": info.get("top_text"),
        "transcript": [[x["w"], x["s"]] for x in words],
        "caption_events": [{"id": i, "time": float(e["time"]), "text": e["text"]} for i, e in enumerate(events)],
        "sound_effects_already_in_clip": existing, "other_loud_sounds_already_in_clip": [float(t) for t in transients],
        "library": {k: v["use"] for k, v in lib.items()},
        "plan_rules": SYSTEM,
    }
    (out_dir / f"{path.stem}.analysis.json").write_text(json.dumps(data, indent=1))
    font = str(FONT).replace(":", "\\:")
    run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-vf",
         f"fps=2,scale=150:-2,drawtext=fontfile={font}:text='%{{pts\\:hms}}':fontsize=15:fontcolor=yellow:borderw=2:x=3:y=3,tile=10x{max(1, int(info['duration'] * 2 // 10 + 1))}",
         "-frames:v", "1", "-q:v", "4", str(out_dir / f"{path.stem}.frames.jpg")])


def glob_escape(s):
    return re.sub(r"([\[\]*?])", r"[\1]", s)


if __name__ == "__main__":
    main()
