#!/usr/bin/env python3
"""Check that "Speak it" judges English drills the way a learner needs.

Synthetic speakers stand in for students, so this is a regression check, not a
calibration: real learner speech with human scores (speechocean762) is the
measure of accuracy. It asks two questions of a running scorer:

1. Clean speech is not flagged. Every drill in the pack is read correctly by
   each --voices voice (American); a word coloured red is a false alarm. The
   --accent-voices (e.g. British) are reported, not failed: other accents are
   not errors, so their red words show how far the scorer is from tolerating
   them.
2. Errors the chapter teaches are caught. Each case in --cases is the drill
   said with one learner error ("He live with his sister."); the target word
   must turn amber or red, as the widget would show it.

    python check_speak_it.py --pack packs/en-explorations-1.tsv \\
        --cases packs/en-explorations-1.speak-checks.tsv \\
        --scorer https://jingo.example.org/practice-score --kokoro-dir ../tts/kokoro

Cases file, tab-separated: exercise_id, target word (as the record labels it,
e.g. "I am"), kind ("text", or "ph" for a Kokoro phoneme string), what is
said, why (the chapter point). Needs kokoro-onnx and numpy; the scorer's
records for the pack must be in place. Requests are paced (--pace) to stay
under the scorer's rate limit.
"""
import argparse
import http.client
import io
import json
import sys
import time
import urllib.request
import uuid
import wave

GOOD, OK, BAD, NA = "good", "ok", "bad", "na"


def band(score):
    """The widget's word colours (PronunciationQuestion.vue)."""
    return GOOD if score >= 75 else OK if score >= 60 else BAD


def word_bands(response):
    """[(word, band, average)] as the widget colours them: the average of the
    word's sounds that were judged (reliable, not abstained, scored)."""
    phones = response.get("phoneme_scores") or []
    out = []
    for w in response.get("words") or []:
        judged = [p["score"] for p in phones[w["start"]: w["start"] + w["len"]]
                  if p.get("score") is not None and p.get("reliable") is not False
                  and p.get("abstain") is not True]
        avg = sum(judged) / len(judged) if judged else None
        out.append((w.get("text"), band(avg) if avg is not None else NA, avg))
    return out


def red_words(response):
    return [w for w, b, _ in word_bands(response) if b == BAD]


def target_band(response, target):
    for w, b, avg in word_bands(response):
        if w == target:
            return b, avg
    raise KeyError(f"no word {target!r} in {[w for w, _, _ in word_bands(response)]}")


def read_tsv(path, columns):
    rows = []
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        if line.strip() and not line.startswith("#"):
            cells = line.split("\t")
            if len(cells) != columns:
                raise SystemExit(f"{path}: need {columns} tab-separated columns, got {line!r}")
            rows.append([c.strip() for c in cells])
    return rows


def wav_bytes(samples, sample_rate):
    import numpy as np
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


def score(url, exercise_id, audio):
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in (("exercise_id", exercise_id), ("language", "en")):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="audio"; filename="a.wav"\r\n'
                 f"Content-Type: audio/wav\r\n\r\n".encode() + audio + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(url, data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.load(resp)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", required=True)
    ap.add_argument("--cases", required=True)
    ap.add_argument("--scorer", required=True, help="the scorer's /practice-score URL")
    ap.add_argument("--kokoro-dir", required=True)
    ap.add_argument("--voices", default="af_heart,am_michael,af_bella,am_adam")
    ap.add_argument("--accent-voices", default="bf_emma")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--pace", type=float, default=3.1, help="seconds between requests")
    ap.add_argument("--out", help="write every response here as JSON")
    args = ap.parse_args()

    from kokoro_onnx import Kokoro
    kokoro = Kokoro(f"{args.kokoro_dir}/kokoro-v1.0.onnx", f"{args.kokoro_dir}/voices-v1.0.bin")
    voices = [v for v in args.voices.split(",") if v]
    accents = [v for v in args.accent_voices.split(",") if v]

    log, failures = [], 0

    def save():
        if args.out:  # after every request, so a long run that stops keeps its results
            json.dump(log, open(args.out, "w"), ensure_ascii=False, indent=1)

    def say(voice, kind, said, exercise_id):
        """The scorer's response, or None (logged) when it errs or doesn't score."""
        # Kokoro's voice names start with b for British English, a for American.
        lang = "en-gb" if voice.startswith("b") else "en-us"
        samples, sr = kokoro.create(said, voice=voice, speed=args.speed, lang=lang,
                                    is_phonemes=(kind == "ph"))
        try:
            result = score(args.scorer, exercise_id, wav_bytes(samples, sr))
        except (OSError, http.client.HTTPException, ValueError) as exc:  # OSError covers URLError and timeouts
            result = {"status": f"error: {exc}"}
        time.sleep(args.pace)
        if result.get("status") != "scored":
            print(f"  ERR  {exercise_id:28} {voice:11} {result.get('status')}")
            log.append({"check": "error", "exercise_id": exercise_id, "voice": voice, "response": result})
            save()
            return None
        return result
    drills = read_tsv(args.pack, 2)
    false_alarms = words = 0
    print("Clean speech: red words are false alarms")
    for ex_id, text in drills:
        for voice in voices + accents:
            result = say(voice, "text", text, ex_id)
            judged = result is not None and any(b != NA for _, b, _ in word_bands(result))
            if not judged:
                # No response, no word labels, or no word with a judged sound: nothing was checked.
                if result is not None:
                    print(f"  {'note' if voice in accents else 'FAIL'} {ex_id:28} {voice:11} no judged words")
                    log.append({"check": "no-judged-words", "exercise_id": ex_id, "voice": voice, "response": result})
                    save()
                failures += voice not in accents
                continue
            red = red_words(result)
            accent = voice in accents
            if not accent:
                words += len(result.get("words") or [])
                false_alarms += len(red)
                failures += bool(red)
            log.append({"check": "clean", "exercise_id": ex_id, "voice": voice, "response": result})
            save()
            if red:
                print(f"  {'note' if accent else 'FAIL'} {ex_id:28} {voice:11} red: {red}")
    print(f"  false alarms: {false_alarms} of {words} words ({voices} voices)")

    print("Learner errors: the target word must turn amber or red")
    cases = read_tsv(args.cases, 5)
    caught = total = 0
    for ex_id, target, kind, said, why in cases:
        for voice in voices:
            result = say(voice, kind, said, ex_id)
            total += 1
            try:
                b, avg = target_band(result, target) if result else (None, None)
            except KeyError as exc:
                print(f"  ERR  {ex_id:28} {voice:11} {exc}")
                b, avg = None, None
            hit = b in (OK, BAD)
            caught += hit
            failures += not hit
            log.append({"check": "learner-error", "exercise_id": ex_id, "voice": voice, "said": said,
                        "target": target, "band": b, "avg": avg, "why": why, "response": result})
            save()
            shown = f"{avg:.0f}" if avg is not None else "-"
            print(f"  {'ok  ' if hit else 'MISS'} {ex_id:28} {voice:11} {said!r:40} {target}: {b} {shown}  ({why})")
    print(f"  caught: {caught} of {total}")
    save()
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
