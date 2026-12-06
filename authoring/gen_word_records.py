#!/usr/bin/env python3
"""Generate jingo phonetics records for a list of words — the reusable authoring
primitive behind content-based pronunciation drills.

For each word it runs G2P (phonemizer + espeak via jingo_engine) and writes one
`{out}/{lang}/{exercise_id}.json` record in the exact shape the scorer's
JsonPhoneticsProvider reads. Words whose G2P coverage is < 1.0 are skipped and
reported (they can't be scored reliably).

G2P runs on the Mac only (the box has no espeak). Copy the resulting {lang}/
records into the scorer's JINGO_RECORDS_DIR (e.g. /opt/libretexts/jingo/records).

Input formats (one entry per line):
    word                     # id auto-derived: es-w-<ascii-slug>
    exercise_id<TAB>word     # explicit id

Usage (in a venv with jingo_engine's G2P extras available):
    python gen_word_records.py --words words.txt --out ./out --lang es
"""
import argparse
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

# jingo_engine is resolved from this repo's vendored engine/src; set
# JINGO_ENGINE_SRC to use a different checkout.
ENGINE_SRC = os.environ.get(
    "JINGO_ENGINE_SRC",
    str(Path(__file__).resolve().parent.parent / "engine" / "src"),
)
sys.path.insert(0, ENGINE_SRC)
from jingo_engine import DEFAULT_VOCAB_PATH            # noqa: E402
from jingo_engine.contract import get_g2p, phonetics_for  # noqa: E402


def slug_id(word, lang):
    ascii_ = unicodedata.normalize("NFKD", word).encode("ascii", "ignore").decode()
    return f"{lang}-w-" + re.sub(r"[^a-z]", "", ascii_.lower())


# A displayable word token: starts with a letter, keeps internal apostrophes/
# hyphens (J'aime, belle-sœur, week-end), drops bare punctuation ("?", ",").
_WORD_TOKEN_RE = re.compile(r"[^\W\d_][\w'’-]*", re.UNICODE)


# How far a group's isolated pronunciation may differ in length from the espeak
# span it is matched to. Connected speech reduces words ("and" ænd -> ɐn), so an
# exact match is too strict; one sound either way still pins the alignment.
_SPAN_LEN_TOLERANCE = 1


def _group_tokens(tokens, spans, lang_code, g2p):
    """Split `tokens` into len(spans) consecutive groups whose isolated phone
    counts best fit the span lengths. Returns the groups, or None when no split
    keeps every group within _SPAN_LEN_TOLERANCE of its span."""
    lengths = [sum(len(w) for w in g2p(tok, lang_code)) for tok in tokens]
    n_tok, n_span = len(tokens), len(spans)
    inf = float("inf")
    # best[i][j]: least total deviation placing the first j tokens in the first i spans.
    best = [[inf] * (n_tok + 1) for _ in range(n_span + 1)]
    back = [[None] * (n_tok + 1) for _ in range(n_span + 1)]
    best[0][0] = 0
    for i in range(1, n_span + 1):
        want = spans[i - 1]["len"]
        for j in range(i, n_tok + 1):
            for k in range(i - 1, j):           # span i covers tokens k..j-1
                if best[i - 1][k] == inf:
                    continue
                dev = abs(sum(lengths[k:j]) - want)
                if dev <= _SPAN_LEN_TOLERANCE and best[i - 1][k] + dev < best[i][j]:
                    best[i][j] = best[i - 1][k] + dev
                    back[i][j] = k
    if best[n_span][n_tok] == inf:
        return None
    groups, j = [], n_tok
    for i in range(n_span, 0, -1):
        k = back[i][j]
        groups.append(tokens[k:j])
        j = k
    return groups[::-1]


def _attach_word_text(text, spans, lang_code=None, g2p=None):
    """Label each espeak word-span with its source token so the UI can colour
    real words. espeak never splits a token, but it MERGES some: across elisions
    (French "Qu'est-ce que") and across English function words ("I am" -> one
    span, aɪɐm). Equal counts make a 1:1 zip safe. With fewer spans than tokens
    and a G2P to measure the tokens, each span is labelled with the words it
    covers ("I am"). When the lengths can't be matched, text is left off and the
    UI falls back to the flat per-sound view."""
    tokens = _WORD_TOKEN_RE.findall(text or "")
    if not spans:
        return spans
    if len(tokens) == len(spans):
        for span, tok in zip(spans, tokens):
            span["text"] = tok
    elif len(tokens) > len(spans) and g2p is not None:
        groups = _group_tokens(tokens, spans, lang_code, g2p)
        if groups is not None:
            for span, group in zip(spans, groups):
                span["text"] = " ".join(group)
    return spans


def record(word, lang, g2p):
    rec = phonetics_for(word, lang, g2p, str(DEFAULT_VOCAB_PATH))
    if rec.get("coverage", 0) < 1.0:
        return None, rec.get("unknown")
    words = _attach_word_text(word, rec.get("words", []), rec.get("espeak_voice"), g2p)
    return {
        "lang": rec.get("lang", lang), "phones": rec["phones"], "ids": rec["ids"],
        "words": words, "coverage": rec.get("coverage", 1.0),
        "unknown": rec.get("unknown", []), "espeak_voice": rec.get("espeak_voice"),
    }, None


def parse_line(line, lang):
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    if "\t" in line:
        ex_id, word = line.split("\t", 1)
        return ex_id.strip(), word.strip()
    return slug_id(line, lang), line


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--words", required=True, help="word list file")
    ap.add_argument("--out", required=True, help="records output dir")
    ap.add_argument("--lang", default="es")
    args = ap.parse_args()

    out_dir = os.path.join(args.out, args.lang)
    os.makedirs(out_dir, exist_ok=True)
    g2p = get_g2p()
    written = skipped = 0
    for raw in open(args.words, encoding="utf-8"):
        parsed = parse_line(raw, args.lang)
        if not parsed:
            continue
        ex_id, word = parsed
        rec, unknown = record(word, args.lang, g2p)
        if rec is None:
            print(f"  skip (coverage<1): {word!r} unknown={unknown}")
            skipped += 1
            continue
        with open(os.path.join(out_dir, ex_id + ".json"), "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)
        written += 1
    print(f"wrote {written} records to {out_dir}  (skipped {skipped})")


if __name__ == "__main__":
    main()
