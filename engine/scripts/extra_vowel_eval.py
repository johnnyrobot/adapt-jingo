#!/usr/bin/env python3
"""Measure the English added-vowel check (languages.en.extra_vowel).

Words are coloured as the ADAPT widget colours them (authoring/check_speak_it.py
word_bands), so the numbers are what a learner would see.

  1. synth <pack.tsv> <records_dir> <kokoro_dir> <out>
       For each drill, Kokoro (af_heart, am_michael) says the sentence with one
       vowel added: before a word-initial s + consonant ("eschool"), inside a
       consonant + r/l/w cluster ("gəreen"), or after a final consonant
       ("bigə"). -> <out>/audio/*.wav, <out>/items.json. Needs kokoro_onnx and
       ffmpeg; Kokoro's own phonemes are used, so the added vowel is exact.
  2. measure <model_dir> <spk_dir> <ins_dir> <records_dir> <so_dir> [calibration.json]
       <spk_dir>: the Speak-it clean audio (items.json with check "clean";
         American voices only are counted). Every wav must be 16 kHz mono
         16-bit, as the engine reads it: convert Kokoro's 24 kHz output first.
       <ins_dir>: step 1's output.
       <so_dir>: a speechocean762 split as english_calibration.py leaves it
         (items.json, audio/, records/en/), normally test.
       Prints: clean native words not green; added-vowel words not green, and
       clips where the check flagged a different word (Kokoro says each word
       separately, so function words come out in full form: "to" as /tuː/);
       learner words the experts rated 10 (perfect) and below 10, not green.

Run each with the engine and authoring/ on the path, e.g.
  PYTHONPATH=engine/src:authoring python engine/scripts/extra_vowel_eval.py measure ...
"""
from __future__ import annotations

import collections
import io
import json
import os
import re
import subprocess
import sys
import wave

VOWELS = set("aeiouæɑɐɒɔəɛɜɚɪʊʌʏøœɤɯɨʉᵻ")
VOICES = ("af_heart", "am_michael")


def _wav16(samples, sr: int) -> bytes:
    import numpy as np
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(np.asarray(samples, dtype=np.float32), -1, 1) * 32767).astype("<i2").tobytes())
    return subprocess.run(["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-ar", "16000", "-ac", "1",
                           "-f", "wav", "pipe:1"], input=buf.getvalue(), capture_output=True, check=True).stdout


def _insertions(phonemes: str):
    """(kind, new phonemes) for the ways one vowel can be added to a word."""
    core = phonemes.replace("ˈ", "").replace("ˌ", "")
    if len(core) < 2:
        return []
    out = []
    if core[0] == "s" and core[1] not in VOWELS:
        out.append(("initial", "ɛ" + phonemes))
    if core[0] not in VOWELS | {"s"} and core[1] in "ɹlw":
        cut = phonemes.index(core[0]) + 1
        out.append(("cluster", phonemes[:cut] + "ə" + phonemes[cut:]))
    if core[-1] not in VOWELS | {"ɹ"}:
        out.append(("final", phonemes + "ə"))
    return out


def synth(pack: str, records: str, kokoro_dir: str, out: str) -> None:
    from kokoro_onnx import Kokoro
    k = Kokoro(f"{kokoro_dir}/kokoro-v1.0.onnx", f"{kokoro_dir}/voices-v1.0.bin")
    os.makedirs(f"{out}/audio", exist_ok=True)
    items = []
    for line in open(pack, encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        ex, text = line.rstrip("\n").split("\t")[:2]
        record = json.load(open(f"{records}/{ex}.json"))
        words = re.findall(r"[A-Za-z’']+", text)
        owner = [i for i, w in enumerate(record["words"]) for _ in re.findall(r"[A-Za-z’']+", w["text"])]
        if len(owner) != len(words):
            print(f"skip {ex}: record words don't match the sentence", file=sys.stderr)
            continue
        said = [k.tokenizer.phonemize(w, "en-us").strip(" .?,") for w in words]
        picked: dict[str, tuple[int, str]] = {}
        for j, p in enumerate(said):
            for kind, new in _insertions(p):
                if kind == "final" and len(words[j]) <= 2:
                    continue  # "at", "is": too short to stand for a final vowel
                picked.setdefault(kind, (j, new))
        for n, (kind, (j, new)) in enumerate(picked.items()):
            phonemes = " ".join(new if i == j else p for i, p in enumerate(said))
            for voice in VOICES:
                path = f"{out}/audio/ins{n}.{ex}.{voice}.wav"
                if not os.path.exists(path):
                    samples, sr = k.create(phonemes, voice=voice, speed=1.0, lang="en-us", is_phonemes=True)
                    open(path, "wb").write(_wav16(samples, sr))
                items.append({"exercise_id": ex, "voice": voice, "kind": kind, "target_word": owner[j],
                              "said": phonemes, "wav": path})
    json.dump(items, open(f"{out}/items.json", "w"), ensure_ascii=False, indent=0)
    print(len(items), dict(collections.Counter(i["kind"] for i in items)))


def measure(model_dir: str, spk: str, ins: str, records: str, so: str, calibration: str | None = None) -> None:
    import check_speak_it as c
    from jingo_engine.engine import Engine, EngineConfig
    kw = {"calibration_path": calibration} if calibration else {}
    eng = Engine(EngineConfig(model_dir, **kw))

    def bands(wav, record, flagged=None):
        payload = eng.score(wav, record)
        payload["words"] = record["words"]
        if flagged is not None:
            flagged.extend(i for i, w in enumerate(payload["word_scores"]) if w.get("extra_vowel"))
        return [b for _, b, _ in c.word_bands(payload)]

    r = collections.Counter()
    for it in json.load(open(f"{spk}/items.json")):
        if it["check"] != "clean" or not it["voice"].startswith("a"):
            continue
        b = [x for x in bands(it["wav"], json.load(open(f"{records}/{it['exercise_id']}.json"))) if x != c.NA]
        r["clean"] += len(b)
        r["clean_marked"] += sum(x in (c.OK, c.BAD) for x in b)
    for it in json.load(open(f"{ins}/items.json")):
        flagged: list[int] = []
        b = bands(it["wav"], json.load(open(f"{records}/{it['exercise_id']}.json")), flagged)
        r["added"] += 1
        r["added_marked"] += b[it["target_word"]] in (c.OK, c.BAD)
        r["added_other"] += any(i != it["target_word"] for i in flagged)  # a correct word flagged
    for it in json.load(open(f"{so}/items.json")):
        path = f"{so}/records/en/{it['id']}.json"
        if not os.path.exists(path):
            continue
        record = json.load(open(path))
        spans = [re.sub(r"[^a-z]", "", w.get("text", "").lower()) for w in record["words"]]
        if spans != [re.sub(r"[^a-z]", "", w["text"].lower()) for w in it["words"]]:
            r["so_skipped_merged"] += 1  # espeak merged or dropped a word: no 1:1 pairing
            continue
        try:
            b = bands(f"{so}/audio/{it['id']}.wav", record)
        except ValueError as e:
            if "too short to align" not in str(e):
                raise
            r["so_skipped_short"] += 1
            continue
        for i, w in enumerate(it["words"]):
            if b[i] != c.NA:
                key = "perfect" if w["accuracy"] == 10 else "lower"
                r[key] += 1
                r[key + "_marked"] += b[i] in (c.OK, c.BAD)
    pct = lambda k: f"{r[k + '_marked']}/{r[k]} ({100 * r[k + '_marked'] / max(r[k], 1):.1f}%)"
    print(f"clean native words not green: {pct('clean')}")
    print(f"added-vowel words not green:  {pct('added')}")
    print(f"added-vowel clips where another (correct) word was flagged: {r['added_other']}/{r['added']}")
    print(f"learner words rated 10, not green: {pct('perfect')}")
    print(f"learner words rated <10, not green: {pct('lower')}")
    print(f"utterances skipped: {r['so_skipped_merged']} with merged words, {r['so_skipped_short']} too short")


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    {"synth": synth, "measure": measure}[cmd](*args)
