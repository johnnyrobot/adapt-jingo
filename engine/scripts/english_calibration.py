#!/usr/bin/env python3
"""Fit and check the English calibration (languages.en) on speechocean762.

speechocean762 (Zhang et al., Interspeech 2021; CC BY 4.0) has adult and child
learners of English, all Mandarin L1, with five experts' accuracy for every
sound (0 wrong, 1 accented, 2 correct) and every word (0-10). Its train and test
splits share no speakers. This script fits on train adults and reports on test
adults, so the reported numbers come from speakers the fit never saw.

Steps, each reading the previous step's output under <work>/<split>/:

  1. prep   <parquet_dir> <work>
       train/test parquet from https://huggingface.co/datasets/mispeech/speechocean762
       -> audio/*.wav, items.json (expert labels), drills.tsv
  2. records: run authoring/gen_word_records.py on drills.tsv with --lang en
       (English G2P records, espeak en-us; English support came with the
       English drills, LT-600), into <work>/<split>/records
  3. score  <model_dir> <work> <split>
       -> raw.jsonl: each sound's raw GOP ratio, scored with no English settings
  4. align  <work> <split>
       -> labeled.jsonl: each scored sound with the expert accuracy of the
          ARPAbet sound(s) it lines up with
  5. fit    <work> [--out en.json]
       -> picks Q and TARGET on train, prints the languages.en block's held-out
          numbers against the current file and their 95% range over speakers

Needs pyarrow (prep) and this package with ctranslate2 (score). Scores depend
slightly on the CPU's int8 kernels, so refit on the hardware you report from.
"""
from __future__ import annotations

import argparse
import bisect
import collections
import json
import math
import os
import random
import statistics
import sys

GOOD, BAD = 1.6, 0.6  # mean expert accuracy (0-2): correct at or above, wrong at or below
# A sound's shift moves the q-th percentile of its ratio over expert-correct
# instances to the ratio the curve maps to target; fit picks q and target on train.
GRID_Q, GRID_TARGET = (0.05, 0.1, 0.2, 0.3), (60.0, 75.0, 85.0, 90.0, 95.0)
SHRINK_K, CAP, MIN_WRONG = 30, 3.0, 10
# Skip a sound whose correct and wrong instances separate with AUC below this.
# ɔ (0.75) is kept: the engine's skip list ignores length marks, so skipping ɔ
# would also skip ɔː (AUC 0.91).
MIN_AUC = 0.70
# The owner kept r-coloured vowels as v1.3 scores them: no shift, and ɜː (in
# v1.3's skip list) stays skipped. speechocean762's reference is non-rhotic, so
# shifts fitted on these sounds would in effect accept non-rhotic vowels.
STILL_SKIPPED = ("ɜː",)


# ---------------------------------------------------------------- prep
def prep(parquet_dir: str, work: str) -> None:
    import pyarrow.parquet as pq

    for split in ("train", "test"):
        os.makedirs(f"{work}/{split}/audio", exist_ok=True)
        items, tsv = [], []
        rows = (r for r in pq.read_table(f"{parquet_dir}/{split}.parquet").to_pylist() if r["age"] >= 16)
        for n, r in enumerate(rows):
            uid = f"so-{split[:2]}-{n:04d}"
            with open(f"{work}/{split}/audio/{uid}.wav", "wb") as fh:
                fh.write(r["audio"]["bytes"])
            items.append({
                "id": uid, "speaker": r["speaker"], "accuracy": r["accuracy"],
                "words": [{"text": w["text"].lower(), "accuracy": w["accuracy"], "phones": w["phones"],
                           "phones_accuracy": w["phones-accuracy"],
                           "mispron": bool(w["mispronunciations"])} for w in r["words"]],
            })
            tsv.append(f"{uid}\t{r['text'].lower()}\n")
        json.dump(items, open(f"{work}/{split}/items.json", "w"))
        open(f"{work}/{split}/drills.tsv", "w").writelines(tsv)
        print(split, len(items), "recordings,", len({i["speaker"] for i in items}), "speakers")


# ---------------------------------------------------------------- score
def score(model_dir: str, work: str, split: str) -> None:
    from dataclasses import replace

    from jingo_engine.calibration import load_calibration
    from jingo_engine.gop import GopScorer
    from jingo_engine.calibration import DEFAULT_VOCAB_PATH

    # Raw ratios do not depend on calibration; drop languages so stored scores are v1.3-equivalent.
    cal = replace(load_calibration(), languages={})
    scorer = GopScorer(model_dir, str(DEFAULT_VOCAB_PATH), calibration=cal)
    records = f"{work}/{split}/records/en"
    out = f"{work}/{split}/raw.jsonl"
    done = {json.loads(x)["id"] for x in open(out)} if os.path.exists(out) else set()
    with open(out, "a") as fh:
        for uid in sorted(f[:-5] for f in os.listdir(records) if f.endswith(".json")):
            if uid in done:
                continue
            record = json.load(open(f"{records}/{uid}.json"))
            try:
                res = scorer.score(f"{work}/{split}/audio/{uid}.wav", record)
            except ValueError as exc:
                fh.write(json.dumps({"id": uid, "error": str(exc)}) + "\n")
                continue
            fh.write(json.dumps({
                "id": uid,
                "phones": [[p.phoneme, p.ratio, p.frames] for p in res.phoneme_scores],
                "words": [{"text": w.get("text"), "start": w["start"], "len": w["len"]}
                          for w in record.get("words", [])],
            }, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- align
# speechocean762's ARPAbet reference is non-rhotic and British-leaning ("for" F AO,
# "not" N AH T, "better" B EH T AH); espeak en-us is rhotic with flaps.
ARPA = {
    "AA": {"ɑ", "ɑː", "ɔ"}, "AE": {"æ"}, "AH": {"ʌ", "ə", "ɐ", "ɑː", "ɔ", "ɚ"},
    "AO": {"ɔ", "ɔː", "ɑː", "ɑ", "ɔːɹ", "ɚ"}, "AW": {"aʊ"}, "AY": {"aɪ"}, "EH": {"ɛ", "e"},
    "ER": {"ɚ", "ɜː", "ɝ"}, "EY": {"eɪ"}, "IH": {"ɪ", "ᵻ", "i", "ə"}, "IY": {"i", "iː"},
    "OW": {"oʊ", "o"}, "OY": {"ɔɪ"}, "UH": {"ʊ", "uː", "u"}, "UW": {"u", "uː", "ʊ", "ə"},
    "B": {"b"}, "CH": {"tʃ"}, "D": {"d", "ɾ"}, "DH": {"ð"}, "F": {"f"}, "G": {"ɡ"}, "HH": {"h"},
    "JH": {"dʒ"}, "K": {"k"}, "L": {"l", "əl"}, "M": {"m"}, "N": {"n", "n̩"}, "NG": {"ŋ"},
    "P": {"p"}, "R": {"ɹ"}, "S": {"s"}, "SH": {"ʃ"}, "T": {"t", "ɾ", "ʔ"}, "TH": {"θ"},
    "V": {"v"}, "W": {"w"}, "Y": {"j"}, "Z": {"z"}, "ZH": {"ʒ"},
}
PAIRS = {  # one espeak sound for two ARPAbet sounds
    ("AA", "R"): {"ɑːɹ", "ɑɹ"}, ("AO", "R"): {"ɔːɹ", "ɔɹ", "oːɹ"}, ("EH", "R"): {"ɛɹ", "eɹ"},
    ("IH", "R"): {"ɪɹ", "iɹ"}, ("IY", "R"): {"ɪɹ", "iɹ"}, ("UH", "R"): {"ʊɹ"}, ("UW", "R"): {"ʊɹ"},
    ("AH", "L"): {"əl"}, ("AH", "R"): {"ɚ"}, ("ER", "R"): {"ɚ", "ɜː"}, ("AY", "ER"): {"aɪɚ"},
    ("AY", "AH"): {"aɪə"}, ("IY", "AH"): {"iə"}, ("T", "SH"): {"tʃ"}, ("D", "ZH"): {"dʒ"},
    ("AW", "ER"): {"aʊɚ"}, ("IH", "AH"): {"ɪɹ"}, ("EH", "AH"): {"ɛɹ"}, ("UH", "AH"): {"ʊɹ"},
    ("EY", "AH"): {"ɛɹ"}, ("AA", "AH"): {"ɑːɹ"}, ("AO", "AH"): {"ɔːɹ"},
}


def _labels(arpa: list[str], acc: list[float], esp: list[str]) -> list[float | None]:
    """Edit-distance alignment; each espeak sound gets the lowest accuracy of the
    ARPAbet sound(s) it matches, or None when it matches none."""
    def one(a, e):
        return e in ARPA.get(a.rstrip("012"), ())

    def two(a1, a2, e):
        return e in PAIRS.get((a1.rstrip("012"), a2.rstrip("012")), ())

    n, m, inf = len(arpa), len(esp), float("inf")
    cost = [[inf] * (m + 1) for _ in range(n + 1)]
    back: list[list[tuple | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    cost[0][0] = 0
    for i in range(n + 1):
        for j in range(m + 1):
            if cost[i][j] == inf:
                continue
            steps = []
            if i < n and j < m:
                steps.append((i + 1, j + 1, 0 if one(arpa[i], esp[j]) else 1.5, "1"))
            if i + 1 < n and j < m and two(arpa[i], arpa[i + 1], esp[j]):
                steps.append((i + 2, j + 1, 0, "2"))
            if i < n:
                steps.append((i + 1, j, 1, "del"))
            if j < m:
                steps.append((i, j + 1, 1, "ins"))
            for ni, nj, c, kind in steps:
                if cost[i][j] + c < cost[ni][nj]:
                    cost[ni][nj], back[ni][nj] = cost[i][j] + c, (kind, i, j)
    labels: list[float | None] = [None] * m
    i, j = n, m
    while i or j:
        kind, pi, pj = back[i][j]
        if kind == "1" and one(arpa[pi], esp[pj]):
            labels[pj] = acc[pi]
        elif kind == "2":
            labels[pj] = min(acc[pi], acc[pi + 1])
        i, j = pi, pj
    return labels


def align(work: str, split: str) -> None:
    items = {i["id"]: i for i in json.load(open(f"{work}/{split}/items.json"))}
    kept = skipped = 0
    with open(f"{work}/{split}/labeled.jsonl", "w") as out:
        for line in open(f"{work}/{split}/raw.jsonl"):
            d = json.loads(line)
            if "error" in d:
                continue
            item, k = items[d["id"]], 0
            rows: list = [[x[0], x[1], x[2], None, False, False] for x in d["phones"]]
            for w in d["words"]:
                toks = [t.strip(".,!?;:").lower() for t in (w["text"] or "").split()]
                cover = item["words"][k:k + len(toks)]
                if not toks or [c["text"] for c in cover] != toks:
                    break
                k += len(toks)
                span = range(w["start"], w["start"] + w["len"])
                labels = _labels([p for c in cover for p in c["phones"]],
                                 [a for c in cover for a in c["phones_accuracy"]],
                                 [d["phones"][i][0] for i in span])
                clean = all(c["accuracy"] >= 9 and not c["mispron"] for c in cover)
                err = any(c["mispron"] for c in cover)
                for i, lab in zip(span, labels):
                    rows[i][3:] = [lab, clean, err]
            else:
                kept += 1
                out.write(json.dumps({"id": d["id"], "speaker": item["speaker"], "phones": rows,
                                      "words": d["words"]}, ensure_ascii=False) + "\n")
                continue
            skipped += 1
    print(f"{split}: {kept} recordings aligned, {skipped} skipped (word text mismatch)")


# ---------------------------------------------------------------- fit
def _calibrate():
    from jingo_engine.gop import calibrate
    return calibrate


def _ratio_for(score: float) -> float:
    calibrate = _calibrate()
    lo, hi = -30.0, 0.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if calibrate(mid) < score else (lo, mid)
    return hi


def _finite(r) -> bool:
    return r is not None and math.isfinite(r)


def r_coloured(phone: str) -> bool:
    """espeak en-us r-coloured vowels: ɚ, ɜː ("bird") and vowel + ɹ."""
    return phone != "ɹ" and ("ɹ" in phone or "ɚ" in phone or "ɝ" in phone or phone == "ɜː")


def fit_language(train: list[dict], q: float, target: float) -> dict:
    """The languages.en block (shifts and skip list) from train only, plus each sound's AUC."""
    good, bad = collections.defaultdict(list), collections.defaultdict(list)
    for u in train:
        for p, r, _f, lab, *_ in u["phones"]:
            if lab is None or not _finite(r):
                continue
            if lab >= GOOD:
                good[p].append(r)
            elif lab <= BAD:
                bad[p].append(r)
    target_ratio = _ratio_for(target)
    shifts = {}
    for p, ratios in good.items():
        if r_coloured(p):
            continue
        ratios = sorted(ratios)
        low = ratios[min(len(ratios) - 1, int(q * len(ratios)))]
        shift = round(min(CAP, (target_ratio - low) * len(ratios) / (len(ratios) + SHRINK_K)), 3)
        if shift > 0:  # shifts only forgive, so a perfect sound still scores 100
            shifts[p] = shift
    auc = {}
    for p, wrong in bad.items():
        if len(wrong) < MIN_WRONG or p not in good:
            continue
        right = sorted(good[p])
        above = sum((len(right) - bisect.bisect_right(right, x))
                    + 0.5 * (bisect.bisect_right(right, x) - bisect.bisect_left(right, x)) for x in wrong)
        auc[p] = round(above / (len(right) * len(wrong)), 3)
    skipped = {p for p, a in auc.items() if a < MIN_AUC} | set(STILL_SKIPPED)
    return {"phone_shifts": {p: v for p, v in sorted(shifts.items()) if p not in skipped},
            "unreliable_phones": sorted(skipped),
            "uncertainty": {"phone_bands": {}},
            "auc": dict(sorted(auc.items()))}


def evaluate(utts: list[dict], cal, lang: str | None) -> dict:
    """Words as the widget colours them (mean of judged sounds; red < 60, amber < 75)."""
    calibrate = _calibrate()
    c = collections.Counter()
    for u in utts:
        ph = u["phones"]
        scores = [calibrate(r + cal.phone_shift(p, lang)) if _finite(r) else 0.0 for p, r, *_ in ph]
        judged = []
        for (p, _r, frames, *_), s in zip(ph, scores):
            rel = cal.phone_is_reliable(p, lang)
            unc = cal.phone_uncertainty(p, s, frames, reliable=rel, lang=lang)
            judged.append(rel and not (unc and unc["abstain"]))
        for w in u["words"]:
            idx = range(w["start"], w["start"] + w["len"])
            js = [scores[i] for i in idx if judged[i]]
            if not js:
                continue
            m = statistics.mean(js)
            band = "g" if m >= 75 else "a" if m >= 60 else "r"
            if ph[idx[0]][4]:
                c["clean"] += 1; c["clean_red"] += band == "r"; c["clean_flag"] += band != "g"
            if ph[idx[0]][5]:
                c["err"] += 1; c["err_red"] += band == "r"; c["err_caught"] += band != "g"
    return {k: round(c[k] / c[k.split("_")[0]], 4) if c[k.split("_")[0]] else None
            for k in ("clean_red", "clean_flag", "err_red", "err_caught")}


def _with_english(cal, block: dict):
    from dataclasses import replace

    from jingo_engine.calibration import _load_language
    return replace(cal, languages={"en": _load_language(block)})


def pick(train: list[dict], before) -> tuple[float, float, dict]:
    """Fewest clean words flagged on train, catching at least as many marked errors as before."""
    floor = evaluate(train, before, "en")["err_caught"]
    if floor is None or evaluate(train, before, "en")["clean_flag"] is None:
        raise SystemExit("train needs both clean and error-marked words")
    best = None
    for q in GRID_Q:
        for target in GRID_TARGET:
            block = fit_language(train, q, target)
            m = evaluate(train, _with_english(before, block), "en")
            if m["err_caught"] >= floor and (best is None or m["clean_flag"] < best[2]["clean_flag"]):
                best = (q, target, m, block)
    if best is None:
        raise SystemExit("no setting in the grid keeps the train catch rate")
    return best[0], best[1], best[3]


def speaker_range(utts: list[dict], before, after, reps: int = 300) -> dict:
    """95% range of the change, resampling speakers (seed fixed)."""
    by = collections.defaultdict(list)
    for u in utts:
        by[u["speaker"]].append(u)
    speakers, rng, diffs = sorted(by), random.Random(602), collections.defaultdict(list)
    for _ in range(reps):
        sample = [u for s in (rng.choice(speakers) for _ in speakers) for u in by[s]]
        a, b = evaluate(sample, before, "en"), evaluate(sample, after, "en")
        for k in a:
            if a[k] is not None and b[k] is not None:  # a sample can lack a class
                diffs[k].append(b[k] - a[k])
    lo, hi = int(0.025 * reps), math.ceil(0.975 * reps) - 1
    return {k: (round(sorted(v)[lo], 4), round(sorted(v)[hi], 4)) for k, v in diffs.items()}


def fit(work: str, out: str | None) -> None:
    from dataclasses import replace

    from jingo_engine.calibration import load_calibration

    train = [json.loads(x) for x in open(f"{work}/train/labeled.jsonl")]
    test = [json.loads(x) for x in open(f"{work}/test/labeled.jsonl")]
    before = replace(load_calibration(), languages={})
    q, target, block = pick(train, before)
    after = _with_english(before, block)
    print(f"picked on train: q={q} target={target}")
    for name, utts in (("train", train), ("test (held out)", test)):
        print(f"{name}: without English settings {evaluate(utts, before, 'en')}")
        print(f"{' ' * len(name)}  with English settings    {evaluate(utts, after, 'en')}")
    print("test change, 95% over speakers:", speaker_range(test, before, after))
    print("skipped in English:", block["unreliable_phones"])
    if out:
        json.dump(block, open(out, "w"), ensure_ascii=False, indent=1)
        print("wrote", out, "- paste all but 'auc' into languages.en of calibration-v1.json")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prep"); p.add_argument("parquet_dir"); p.add_argument("work")
    p = sub.add_parser("score"); p.add_argument("model_dir"); p.add_argument("work"); p.add_argument("split")
    p = sub.add_parser("align"); p.add_argument("work"); p.add_argument("split")
    p = sub.add_parser("fit"); p.add_argument("work"); p.add_argument("--out")
    a = ap.parse_args()
    if a.cmd == "prep":
        prep(a.parquet_dir, a.work)
    elif a.cmd == "score":
        score(a.model_dir, a.work, a.split)
    elif a.cmd == "align":
        align(a.work, a.split)
    else:
        fit(a.work, a.out)


if __name__ == "__main__":
    sys.exit(main())
