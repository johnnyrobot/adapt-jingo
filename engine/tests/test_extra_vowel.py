"""English extra_vowel: a vowel heard where the record has none ("eschool")
makes that word amber; other languages are scored as before."""
import json
from dataclasses import replace

import numpy as np
import pytest

from jingo_engine.calibration import (DEFAULT_VOCAB_PATH, ExtraVowelCheck, LanguageCalibration,
                                      _load_extra_vowel, load_calibration)
from jingo_engine.engine import build_payload
from jingo_engine.gop import GopScorer, _gap_word, _variant_groups, log_softmax

VOCAB = json.loads(DEFAULT_VOCAB_PATH.read_text())
CHECK = ExtraVowelCheck(min_peak=0.9, word_cap=70.0)


def with_english(check=CHECK):
    return replace(load_calibration(), languages={"en": LanguageCalibration(extra_vowel=check)})


def score(words, frames, *, lang="en", cal=None):
    """``words`` is a list of phone lists. Each frame is a dict of token -> logit
    (None is the blank); every other token sits at -12."""
    scorer = GopScorer.__new__(GopScorer)
    scorer._vocab = VOCAB
    scorer._groups = _variant_groups(str(DEFAULT_VOCAB_PATH))
    scorer._cal = cal or with_english()
    logits = np.full((len(frames), len(VOCAB)), -12.0)
    for t, heard in enumerate(frames):
        for token, logit in heard.items():
            logits[t, 0 if token is None else VOCAB[token]] = logit
    scorer._frame_logprobs = lambda _: (log_softmax(logits), 1.0)
    phones = [p for w in words for p in w]
    spans, start = [], 0
    for w in words:
        spans.append({"start": start, "len": len(w)})
        start += len(w)
    record = {"phones": phones, "ids": [VOCAB[p] for p in phones], "words": spans, "lang": lang}
    return scorer.score("unused.wav", record), record


def said(*tokens):
    """Clean frames: each token at 0 with a blank between."""
    out = [{None: 0.0}]
    for token in tokens:
        out += [{token: 0.0}, {None: 0.0}]
    return out


# A vowel the alignment can't place: the blank beats every record sound there,
# yet the model is far surer of the vowel than of the blank.
ADDED_E = {"ɛ": 0.0, None: -5.0}
SCHOOL = [["s", "k", "uː", "l"]]


def test_an_added_vowel_before_school_makes_it_amber():
    res, _ = score(SCHOOL, [ADDED_E] + said("s", "k", "uː", "l"))
    assert res.extra_vowel_words == [0]
    assert all(p.score <= 70.0 for p in res.phoneme_scores)


def test_school_said_cleanly_stays_green():
    res, _ = score(SCHOOL, said("s", "k", "uː", "l"))
    assert res.extra_vowel_words == []
    assert all(p.score == 100.0 for p in res.phoneme_scores)


def test_a_faint_vowel_is_not_enough():
    faint = {"ɛ": -1.0, None: 0.0}  # vowel well under 0.9
    res, _ = score(SCHOOL, [faint] + said("s", "k", "uː", "l"))
    assert res.extra_vowel_words == []


@pytest.mark.parametrize("lang", ["es", "fr", None])
def test_other_languages_are_not_checked(lang):
    res, _ = score(SCHOOL, [ADDED_E] + said("s", "k", "uː", "l"), lang=lang)
    assert res.extra_vowel_words == []
    assert all(p.score == 100.0 for p in res.phoneme_scores)


def test_a_vowel_after_a_final_consonant_marks_that_word_only():
    words = [["b", "ɪ", "ɡ"], ["d", "ɔ", "ɡ"]]
    frames = said("b", "ɪ", "ɡ") + [{"ə": 0.0, None: -5.0}] + said("d", "ɔ", "ɡ")
    res, record = score(words, frames)
    assert res.extra_vowel_words == [0]
    assert [p.score for p in res.phoneme_scores] == [70.0] * 3 + [100.0] * 3
    payload = build_payload(res, record, calibration=with_english())
    assert [w.get("extra_vowel") for w in payload["word_scores"]] == [True, None]


def test_a_word_already_below_the_cap_keeps_its_score():
    weak = {"k": -4.0, "ʊ": 0.0}  # k heard as something else
    frames = [ADDED_E, {None: 0.0}, {"s": 0.0}, {None: 0.0}, weak, {None: 0.0},
              {"uː": 0.0}, {None: 0.0}, {"l": 0.0}, {None: 0.0}]
    capped, _ = score(SCHOOL, frames)
    plain, _ = score(SCHOOL, frames, cal=with_english(None))
    assert plain.phoneme_scores[1].score < 70.0
    assert capped.phoneme_scores[1].score == plain.phoneme_scores[1].score


def test_payload_has_no_extra_vowel_key_without_the_check():
    res, record = score(SCHOOL, [ADDED_E] + said("s", "k", "uː", "l"), lang="es")
    payload = build_payload(res, record, calibration=with_english())
    assert all("extra_vowel" not in w for w in payload["word_scores"])


@pytest.mark.parametrize("gap, expected", [
    (0, 0),   # before the first sound
    (1, 0),   # inside "to"
    (2, 1),   # "to eschool": the next word starts with s + consonant
    (3, 1),   # inside "school"
    (6, 1),   # after the last sound
])
def test_gap_word_for_to_school(gap, expected):
    # "to school": t uː | s k uː l (unit gaps 0..6)
    words = [0, 0, 1, 1, 1, 1]
    phones = ["t", "uː", "s", "k", "uː", "l"]
    assert _gap_word(gap, words, phones) == expected


def test_gap_word_between_words_prefers_a_final_consonant():
    # "big apple"-like: ɡ | æ ... and "the dog": ə | d
    assert _gap_word(1, [0, 1], ["ɡ", "æ"]) == 0
    assert _gap_word(1, [0, 1], ["ə", "d"]) == 1


def test_packaged_check_is_english_only():
    cal = load_calibration()
    assert cal.extra_vowel("en") == ExtraVowelCheck(min_peak=0.9, word_cap=70.0)
    assert cal.extra_vowel("es") is None and cal.extra_vowel("fr") is None and cal.extra_vowel(None) is None


@pytest.mark.parametrize("raw", [{"min_peak": 0.0, "word_cap": 70}, {"min_peak": 1.5, "word_cap": 70},
                                 {"min_peak": 0.9, "word_cap": 120}])
def test_bad_settings_are_refused(raw):
    with pytest.raises(ValueError):
        _load_extra_vowel(raw)
