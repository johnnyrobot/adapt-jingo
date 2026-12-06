#!/usr/bin/env python3
"""Check pre-rendered "Hear it" clips before placing them in the cache.

    python3 scripts/check_clips.py <clips_dir>      # reads <clips_dir>/manifest.tsv

For each clip in the manifest ("<file>\t<lang>\t<text>") it checks:

- words: Whisper's transcript matches the prompt (the clip says what the
  widget shows). Needs mlx-whisper (Apple Silicon); without it the run fails
  unless --no-words is given.
- cut-off: there is silence before and after the speech, so no sound was
  clipped at either end (the service pads TTS_PAD_LEAD_S before and
  TTS_PAD_TRAIL_S after; the minimums here sit well below the defaults).
- added vowel: a prompt that starts with s, sh or f starts with that hiss, not
  with a voiced lead-in ("uh-sleeps"). Kokoro adds one to some lone words,
  and it models the very error ("eschool") ESL learners are taught to avoid.
  render_clips.py --trim-onset removes it.
- distortion: the peak stays below -1 dBFS.
- level: speech loudness is within 4 dB of the set's median, so clips play at
  an even volume.
- pace: speech seconds per word within 2x of the median, so no clip is rushed
  or dragged. Single words are compared with single words and sentences with
  sentences, since a word said alone takes longer than one inside a sentence.

--alias prompt=heard accepts a known spelling variant in the transcript, such
as a name Whisper spells differently (--alias tatiana=tatyana).

Exit status is 1 when any clip fails a check. Run it after render_clips.py.
"""
import argparse
import re
import statistics
import subprocess
import sys
from pathlib import Path

import numpy as np

SR = 16000
SILENCE_DBFS = -45.0
MIN_LEAD_S = 0.05
MIN_TRAIL_S = 0.15
MAX_PEAK_DBFS = -1.0
LEVEL_TOLERANCE_DB = 4.0
PACE_RATIO = 2.0
# Zero crossings per second: a hiss (s, f, sh) crosses far more often than a
# voiced sound. Per second, not per sample, so the check (16 kHz) and the trim
# in render_clips.py (Kokoro's 24 kHz) agree.
HISS_ZCR_HZ = 4800
VOICED_ZCR_HZ = 2400
WHISPER_REPO = "mlx-community/whisper-large-v3-mlx"


def decode(path):
    raw = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path),
                          "-f", "f32le", "-ac", "1", "-ar", str(SR), "pipe:1"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def db(x):
    return 20 * np.log10(max(float(x), 1e-9))


def speech_span(samples, frame_s=0.01):
    """First and last 10 ms frame louder than SILENCE_DBFS, in seconds."""
    n = int(SR * frame_s)
    frames = samples[: len(samples) // n * n].reshape(-1, n)
    loud = np.where([db(np.sqrt(np.mean(f ** 2))) > SILENCE_DBFS for f in frames])[0]
    if not len(loud):
        return None
    return loud[0] * frame_s, (loud[-1] + 1) * frame_s


def voiced_lead_in(samples, sample_rate, frame_s=0.01):
    """Voiced sound before an opening fricative, as (speech start, hiss start)
    in seconds, or None. A fricative frame is noisy (over HISS_ZCR_HZ zero
    crossings a second); a voiced frame is periodic (under VOICED_ZCR_HZ) and
    clearly audible."""
    n = int(sample_rate * frame_s)
    frames = samples[: len(samples) // n * n].reshape(-1, n)
    energy = [db(np.sqrt(np.mean(f ** 2))) for f in frames]
    zcr = (np.abs(np.diff(np.sign(frames), axis=1)) > 0).mean(axis=1) * sample_rate
    loud = [i for i, e in enumerate(energy) if e > SILENCE_DBFS]
    if not loud:
        return None
    start = loud[0]
    window = range(start, min(start + int(0.3 / frame_s), len(frames)))
    hiss = next((i for i in window if zcr[i] > HISS_ZCR_HZ and energy[i] > SILENCE_DBFS), None)
    if hiss is None:
        return None
    voiced = sum(1 for i in range(start, hiss) if zcr[i] < VOICED_ZCR_HZ and energy[i] > -35)
    # Under ~40 ms a listener hears a soft onset, not an extra vowel.
    if voiced * frame_s < 0.04:
        return None
    return start * frame_s, hiss * frame_s


def starts_with_hiss(text):
    return re.match(r"\W*(s|f)", text.lower()) is not None


def words(text):
    text = text.lower().replace("’", "'").replace("‘", "'")
    return re.findall(r"[a-z0-9']+", text)


def measure(path, text):
    samples = decode(path)
    total = len(samples) / SR
    span = speech_span(samples)
    if span is None:
        return {"total": total, "silent": True}
    start, end = span
    speech = samples[int(start * SR): int(end * SR)]
    return {
        "total": total,
        "lead": start,
        "trail": total - end,
        "peak": db(np.max(np.abs(samples))),
        "level": db(np.sqrt(np.mean(speech ** 2))),
        "per_word": (end - start) / max(len(words(text)), 1),
        "lead_in": voiced_lead_in(samples, SR) if starts_with_hiss(text) else None,
    }


def transcriber():
    try:
        import mlx_whisper
    except ImportError:
        return None
    return lambda path: mlx_whisper.transcribe(
        str(path), path_or_hf_repo=WHISPER_REPO, language="en",
        condition_on_previous_text=False)["text"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clips")
    ap.add_argument("--alias", action="append", default=[], metavar="PROMPT=HEARD",
                    help="accept HEARD for the word PROMPT in the transcript")
    ap.add_argument("--no-words", action="store_true",
                    help="skip the Whisper words check (when mlx-whisper can't run)")
    args = ap.parse_args()
    aliases = dict(a.lower().split("=", 1) for a in args.alias)
    root = Path(args.clips)
    rows = [line.rstrip("\n").split("\t") for line in open(root / "manifest.tsv", encoding="utf-8")
            if line.strip()]
    asr = None if args.no_words else transcriber()
    if asr is None and not args.no_words:
        raise SystemExit("mlx-whisper is not installed: install it, or pass --no-words "
                         "to skip the words check")

    results = []
    for name, _lang, text in rows:
        m = measure(root / name, text)
        m.update(name=name, text=text, heard=asr(root / name).strip() if asr else None)
        results.append(m)

    voiced = [r for r in results if not r.get("silent")]
    med_level = statistics.median(r["level"] for r in voiced)
    def single(r):
        return len(words(r["text"])) == 1

    med_pace = {kind: statistics.median([r["per_word"] for r in voiced if single(r) == kind] or [1])
                for kind in (True, False)}
    failures = 0
    for r in results:
        problems = []
        if r.get("silent"):
            problems.append("no speech")
        else:
            heard = [aliases.get(w, w) for w in words(r["heard"] or "")]
            expected = [aliases.get(w, w) for w in words(r["text"])]
            if r["heard"] is not None and heard != expected:
                problems.append(f"heard {r['heard']!r}")
            if r["lead"] < MIN_LEAD_S or r["trail"] < MIN_TRAIL_S:
                problems.append(f"cut-off? lead {r['lead']:.2f}s trail {r['trail']:.2f}s")
            if r["lead_in"]:
                ms = (r["lead_in"][1] - r["lead_in"][0]) * 1000
                problems.append(f"added vowel: {ms:.0f} ms of voice before the first sound")
            if r["peak"] > MAX_PEAK_DBFS:
                problems.append(f"peak {r['peak']:.1f} dBFS")
            if abs(r["level"] - med_level) > LEVEL_TOLERANCE_DB:
                problems.append(f"level {r['level'] - med_level:+.1f} dB from median")
            ratio = r["per_word"] / med_pace[single(r)]
            if not 1 / PACE_RATIO <= ratio <= PACE_RATIO:
                problems.append(f"pace {ratio:.2f}x median")
        failures += bool(problems)
        status = "FAIL" if problems else "ok  "
        detail = "; ".join(problems) if problems else (
            f"{r['total']:.2f}s, level {r['level']:.1f} dB, peak {r['peak']:.1f} dBFS")
        print(f"{status} {r['name']:34} {detail}")
    print(f"{len(results) - failures}/{len(results)} clips pass")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
