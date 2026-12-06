#!/usr/bin/env python3
"""Render "Hear it" clips with Kokoro for cache placement on another engine's box.

The live box runs one engine (Polly) with no credentials, so it serves only what
is already in its cache. This build-time step renders drills with Kokoro on the
Mac, through the service's own provider and shaping code, and writes the clips
plus manifest.tsv for cache_place.py:

    python3 scripts/render_clips.py <drills.tsv> <out_dir> --rate 0.9

then place them from INSIDE the container: see "English clips rendered with
Kokoro" in tts/README.md for the order and the docker cp steps.

<drills.tsv> is "<exercise_id>\t<text>" per line (# comments allowed), the
format authoring/gen_word_records.py reads. The text must be EXACTLY what the
widget sends to /say (the drill prompt), because the cache key includes it.

Padding, tempo and encoding come from the service's own _pad and _f32_to_mp3,
so a clip matches what /say would produce. Pass the box's settings: --rate is
its TTS_RATE (0.9 on the live box), and TTS_PAD_LEAD_S / TTS_PAD_TRAIL_S /
TTS_MP3_KBPS, if the box overrides them, must be set the same way here.

Check the clips with check_clips.py before placing them. Two fixes for what it
finds, each applied only to the drills named:

    --say-as ID=TEXT   synthesize TEXT for drill ID; the manifest (and so the
                       cache key) keeps the drill's prompt. Kokoro ends some
                       sentences with a breath that sounds like an extra "s"
                       ("We are not thin." heard as "thins"); dropping the
                       final period avoids it.
    --trim-onset ID    cut the voiced lead-in Kokoro puts before an opening
                       s/f in some lone words ("uh-sleeps").

Needs the service's requirements (tts/requirements.txt) and the Kokoro model
(scripts/fetch_kokoro.sh).
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

TTS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_clips import voiced_lead_in  # noqa: E402

FADE_S = 0.005


def read_drills(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        if line.strip() and not line.startswith("#"):
            if "\t" not in line:
                raise SystemExit(f"{path}: need '<exercise_id>\\t<text>', got {line!r}")
            ex_id, text = line.split("\t", 1)
            rows.append((ex_id.strip(), text.strip()))
    return rows


def trim_onset(samples, sample_rate):
    """Drop a voiced lead-in before the opening fricative, with a short fade-in
    so the cut doesn't click. Returns None when there is no lead-in to cut."""
    lead_in = voiced_lead_in(samples, sample_rate)
    if lead_in is None:
        return None
    cut = samples[int(lead_in[1] * sample_rate):].copy()
    fade = int(FADE_S * sample_rate)
    cut[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
    return cut


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("drills")
    ap.add_argument("out")
    ap.add_argument("--rate", type=float, required=True, help="the box's TTS_RATE")
    ap.add_argument("--lang", default="en")
    ap.add_argument("--espeak-lang", default="en-us", help="Kokoro's G2P language")
    ap.add_argument("--voice", default="af_heart")
    # Kokoro's own pacing, before the box's tempo. The service defaults to 0.8.
    ap.add_argument("--speed", type=float, default=0.9)
    ap.add_argument("--model-dir", default=str(TTS_DIR / "kokoro"))
    ap.add_argument("--say-as", action="append", default=[], metavar="ID=TEXT",
                    help="synthesize TEXT for drill ID, keeping its prompt in the manifest")
    ap.add_argument("--trim-onset", action="append", default=[], metavar="ID",
                    help="cut a voiced lead-in before the opening s/f of drill ID")
    args = ap.parse_args()
    say_as = dict(a.split("=", 1) for a in args.say_as)
    trim = set(args.trim_onset)

    # The service reads its settings at import, so set them first.
    cache_dir = tempfile.mkdtemp(prefix="render-clips-")
    os.environ.update({
        "TTS_ENGINE": "kokoro",
        "TTS_DEFAULT_LANG": args.lang,
        "KOKORO_VOICES": json.dumps({args.lang: args.voice}),
        "KOKORO_LANG_CODES": json.dumps({args.lang: args.espeak_lang}),
        "KOKORO_MODEL_PATH": os.path.join(args.model_dir, "kokoro-v1.0.onnx"),
        "KOKORO_VOICES_PATH": os.path.join(args.model_dir, "voices-v1.0.bin"),
        "TTS_SPEED": str(args.speed),
        "TTS_RATE": str(args.rate),
        # app.main creates its cache dir on import; keep that out of the way.
        "TTS_CACHE_DIR": cache_dir,
    })
    sys.path.insert(0, str(TTS_DIR))
    try:
        render(args, say_as, trim)
    finally:
        shutil.rmtree(cache_dir, ignore_errors=True)


def render(args, say_as, trim):
    # app.main builds the provider TTS_ENGINE names (Kokoro, set above) on import.
    from app.main import _f32_to_mp3, _pad, _provider as kokoro  # noqa: E402

    if not kokoro.available:
        raise SystemExit(f"Kokoro model not found in {args.model_dir}: run scripts/fetch_kokoro.sh")

    os.makedirs(args.out, exist_ok=True)
    # A stale manifest next to a half-finished run would place old clips.
    manifest_path = os.path.join(args.out, "manifest.tsv")
    if os.path.exists(manifest_path):
        os.remove(manifest_path)
    manifest = []
    drills = read_drills(args.drills)
    unknown = (set(say_as) | trim) - {ex_id for ex_id, _ in drills}
    if unknown:
        raise SystemExit(f"--say-as/--trim-onset name drills not in {args.drills}: {sorted(unknown)}")
    for ex_id, text in drills:
        name = f"{ex_id}.mp3"
        samples, sample_rate = kokoro.synthesize(say_as.get(ex_id, text), args.lang)
        if ex_id in trim:
            trimmed = trim_onset(samples, sample_rate)
            if trimmed is None:
                raise SystemExit(f"{ex_id}: --trim-onset found no voiced lead-in to cut")
            samples = trimmed
        mp3 = _f32_to_mp3(_pad(samples, sample_rate), sample_rate)
        # Write to a temp name and rename, so an interrupted run never leaves a
        # half-written clip behind.
        dest = os.path.join(args.out, name)
        with open(dest + ".part", "wb") as fh:
            fh.write(mp3)
        os.replace(dest + ".part", dest)
        manifest.append(f"{name}\t{args.lang}\t{text}\n")
        print(ex_id, flush=True)
    with open(manifest_path, "w", encoding="utf-8") as fh:
        fh.writelines(manifest)


if __name__ == "__main__":
    main()
