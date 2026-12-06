#!/usr/bin/env python3
"""Render "Hear it" clips with Phonon (Ollama) for cache placement.

Phonon runs in Ollama on Apple Silicon (MLX runner), so it can't run on the
deployment box. This is a build-time step on the Mac: render each drill here,
then place the clips into the box's cache with cache_place.py.

    python3 render_phonon.py <drills.tsv> <out_dir> [--takes 3] [--model phonon:en]
    # then pick one take per drill, write <out_dir>/manifest.tsv, and place the
    # clips from INSIDE the container: see "English clips rendered with Phonon"
    # in tts/README.md for the order and the docker cp steps.

<drills.tsv> is "<exercise_id>\t<text>" per line (# comments allowed), the
format authoring/gen_word_records.py reads. The text must be EXACTLY what the
widget sends to /say (the drill prompt), because the cache key includes it.

Each clip is shaped the way the service shapes its own synthesis, so a cached
Phonon clip sounds like a Polly one in timing: 0.12 s lead and 0.30 s trail
silence, then the box's TTS_RATE tempo (default 0.9 here), MP3 at 96 kbps.
Phonon samples at temperature 0.3, so takes differ slightly; render a few and
keep the one the scorer rates best.

Use phonon:en (31M, Apache-2.0). phonon:40m-en is CC BY-NC 4.0.
"""
import argparse
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

# Padding and bitrate come from the service's own config, so the clips keep
# matching what /say would produce if those defaults change.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config  # noqa: E402

OLLAMA = os.environ.get("OLLAMA_URL", "http://localhost:11434")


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


def render(model, text):
    body = json.dumps({"model": model, "input": text, "response_format": "wav"}).encode()
    req = urllib.request.Request(f"{OLLAMA}/v1/audio/speech", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        return resp.read()


def to_mp3(wav, dest, rate, lead_s, trail_s, kbps):
    filters = f"adelay={int(lead_s * 1000)}:all=1,apad=pad_dur={trail_s:.2f}"
    if abs(rate - 1.0) > 1e-3:
        filters += f",atempo={rate:.3f}"
    # Encode to a temp name and rename, so an interrupted run never leaves a
    # half-written take that a rerun would skip as done.
    tmp = dest + ".part"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", "pipe:0",
                    "-af", filters, "-ac", "1", "-b:a", f"{kbps}k", "-f", "mp3", tmp],
                   input=wav, check=True)
    os.replace(tmp, dest)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("drills")
    ap.add_argument("out")
    ap.add_argument("--takes", type=int, default=3)
    ap.add_argument("--model", default="phonon:en")
    # The live box sets TTS_RATE=0.9; the service's own default is 1.0.
    ap.add_argument("--rate", type=float, default=0.9, help="the box's TTS_RATE")
    ap.add_argument("--lead", type=float, default=config.PAD_LEAD_S)
    ap.add_argument("--trail", type=float, default=config.PAD_TRAIL_S)
    ap.add_argument("--kbps", type=int, default=int(config.MP3_KBPS))
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    for ex_id, text in read_drills(args.drills):
        for take in range(1, args.takes + 1):
            dest = os.path.join(args.out, f"{ex_id}.t{take}.mp3")
            if not os.path.exists(dest):
                to_mp3(render(args.model, text), dest, args.rate, args.lead, args.trail,
                       args.kbps)
        print(ex_id, flush=True)


if __name__ == "__main__":
    main()
