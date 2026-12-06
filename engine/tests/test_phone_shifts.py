"""Per-language calibration (languages.<lang>): sound shifts, skip list and
bands apply to that language only; every other language is scored as before."""
import json
from dataclasses import replace

import numpy as np
import pytest

from jingo_engine.calibration import DEFAULT_VOCAB_PATH, LanguageCalibration, load_calibration
from jingo_engine.engine import build_payload
from jingo_engine.gop import GopScorer, _variant_groups, calibrate, log_softmax

VOCAB = json.loads(DEFAULT_VOCAB_PATH.read_text())


def score(phones, heard_logit, *, lang, cal=None):
    """Each phone gets one frame; the canonical phone's logit sits heard_logit
    below a competitor's, so its raw GOP ratio is negative."""
    scorer = GopScorer.__new__(GopScorer)
    scorer._vocab = VOCAB
    scorer._groups = _variant_groups(str(DEFAULT_VOCAB_PATH))
    if cal is not None:
        scorer._cal = cal
    logits = np.full((2 * len(phones) + 1, len(VOCAB)), -12.0)
    logits[::2, 0] = 0.0
    for i, phone in enumerate(phones):
        logits[2 * i + 1, VOCAB[phone]] = -heard_logit
        logits[2 * i + 1, VOCAB["ʊ"]] = 0.0  # competitor
    scorer._frame_logprobs = lambda _: (log_softmax(logits), 1.0)
    record = {"phones": phones, "ids": [VOCAB[p] for p in phones],
              "words": [{"start": 0, "len": len(phones)}]}
    if lang is not None:
        record["lang"] = lang
    return scorer.score("unused.wav", record), record


def with_english(**fields):
    return replace(load_calibration(), languages={"en": LanguageCalibration(**fields)})


def test_shift_raises_only_its_language_and_sound():
    cal = with_english(phone_shifts={"ɪ": 1.0})
    en, _ = score(["ɪ", "t"], 2.0, lang="en", cal=cal)
    es, _ = score(["ɪ", "t"], 2.0, lang="es", cal=cal)
    raw = en.phoneme_scores[0].ratio
    assert en.phoneme_scores[0].score == round(calibrate(raw + 1.0), 1)
    assert en.phoneme_scores[1].score == round(calibrate(raw), 1)  # t has no shift
    assert es.phoneme_scores[0].score == round(calibrate(raw), 1)
    assert es.phoneme_scores[0].ratio == raw  # evidence is reported unshifted


def test_shift_never_scores_above_100():
    res, _ = score(["ɪ"], 2.0, lang="en", cal=with_english(phone_shifts={"ɪ": 9.0}))
    assert res.phoneme_scores[0].score == 100


def test_negative_shift_makes_a_sound_stricter():
    strict, _ = score(["ɪ"], 1.0, lang="en", cal=with_english(phone_shifts={"ɪ": -1.0}))
    plain, _ = score(["ɪ"], 1.0, lang="en", cal=with_english())
    assert strict.phoneme_scores[0].score < plain.phoneme_scores[0].score


def test_unaligned_sound_still_scores_zero():
    assert calibrate(float("-inf") + 3.0) == 0.0


def test_scorer_uses_the_curve_of_its_own_calibration():
    cal = replace(load_calibration(), curve_midpoint=-1.0)
    res, _ = score(["ɪ"], 2.0, lang="es", cal=cal)
    raw = res.phoneme_scores[0].ratio
    assert res.phoneme_scores[0].score == round(calibrate(raw, -1.0, cal.curve_slope), 1)
    assert res.phoneme_scores[0].score != round(calibrate(raw), 1)


@pytest.mark.parametrize("lang", ["es", "fr", None, "de"])
def test_languages_without_an_entry_match_the_global_settings(lang):
    cal = load_calibration()
    for phone in VOCAB:
        assert cal.phone_shift(phone, lang) == 0.0
        assert cal.phone_is_reliable(phone, lang) == cal.phone_is_reliable(phone)
        for frames, reliable in ((0, True), (3, True), (3, False)):
            assert (cal.phone_uncertainty(phone, 70.0, frames, reliable=reliable, lang=lang)
                    == cal.phone_uncertainty(phone, 70.0, frames, reliable=reliable))


@pytest.mark.parametrize("lang", ["es", "fr"])
def test_spanish_and_french_payloads_are_unchanged(lang):
    """Same audio and record, scored with and without the English entry."""
    phones = ["a", "s", "e", "z", "ʁ", "o"]
    cal = load_calibration()
    before = replace(cal, languages={})
    res_new, record = score(phones, 1.5, lang=lang, cal=cal)
    res_old, _ = score(phones, 1.5, lang=lang, cal=before)
    assert build_payload(res_new, record, calibration=cal) == build_payload(res_old, record, calibration=before)


def test_english_judges_sounds_the_spanish_and_french_bands_skipped():
    cal = load_calibration()
    for phone in ("z", "w", "aɪ", "iː", "f"):
        assert cal.phone_uncertainty(phone, 90.0, 3, reliable=True)["abstain"] is True
        en = cal.phone_uncertainty(phone, 90.0, 3, reliable=cal.phone_is_reliable(phone, "en"), lang="en")
        assert en["abstain"] is False, phone
        assert en["band"] == cal.uncertainty.default_band  # no English bands


def test_english_skip_list_replaces_the_global_one():
    cal = load_calibration()
    assert not cal.phone_is_reliable("dʒ") and cal.phone_is_reliable("dʒ", "en")
    assert cal.phone_is_reliable("ᵻ") and not cal.phone_is_reliable("ᵻ", "en")
    assert not cal.phone_is_reliable("ɜː", "en")  # r-coloured vowels stay as in v1.3
    assert cal.phone_is_reliable("ɔː", "en")
    u = cal.phone_uncertainty("ᵻ", 90.0, 3, reliable=False, lang="en")
    assert u["abstain"] is True and u["reason"] == "quarantined_phone"


def test_english_payload_counts_z_in_the_word_score():
    cal = load_calibration()
    res, record = score(["ɹ", "aɪ", "d", "z"], 1.0, lang="en", cal=cal)
    payload = build_payload(res, record, calibration=cal)
    z = payload["phoneme_scores"][3]
    assert z["reliable"] is True and z["abstain"] is False
    assert payload["word_scores"][0]["reliable"] is True


R_COLOURED = {"ɚ", "ɜː", "ɑːɹ", "ɔːɹ", "ɛɹ", "ɪɹ", "ʊɹ", "aɪɚ", "aʊɚ", "oːɹ"}


def test_packaged_english_entry():
    en = load_calibration().languages["en"]
    assert len(en.phone_shifts) > 20 and set(en.phone_shifts) <= set(VOCAB)
    # Shifts only forgive, so a perfect English sound still scores 100.
    assert all(0.0 < v <= 3.0 for v in en.phone_shifts.values())
    assert all(round(calibrate(min(0.0, v)), 1) == 100.0 for v in en.phone_shifts.values())
    assert not set(en.phone_shifts) & R_COLOURED  # scored as in v1.3
    assert not set(en.phone_shifts) & en.unreliable_phones
    assert en.unreliable_phones == frozenset({"ᵻ", "ɜː"})
    assert en.phone_bands == {}


def score_frames(phones, heard, *, lang, cal):
    """One frame per entry of ``heard``: that token at 0, every other at -12
    (None is a blank frame)."""
    scorer = GopScorer.__new__(GopScorer)
    scorer._vocab = VOCAB
    scorer._groups = _variant_groups(str(DEFAULT_VOCAB_PATH))
    scorer._cal = cal
    logits = np.full((len(heard), len(VOCAB)), -12.0)
    for t, token in enumerate(heard):
        logits[t, 0 if token is None else VOCAB[token]] = 0.0
    scorer._frame_logprobs = lambda _: (log_softmax(logits), 1.0)
    record = {"phones": phones, "ids": [VOCAB[p] for p in phones],
              "words": [{"start": 0, "len": len(phones)}], "lang": lang}
    return scorer.score("unused.wav", record)


ARE = {"ɑːɹ": (("ɑː", "ɚ"), ("ɹ", "ɚ"))}


def test_a_split_sound_scores_100_when_heard_as_its_parts():
    cal = with_english(phone_parts=ARE)
    res = score_frames(["ɑːɹ"], [None, "ɑː", None, "ɹ", None], lang="en", cal=cal)
    assert res.phoneme_scores[0].score == 100.0
    assert res.phoneme_scores[0].frames == 2  # both parts' frames
    whole = score_frames(["ɑːɹ"], [None, "ɑː", None, "ɹ", None], lang="en", cal=with_english())
    assert whole.phoneme_scores[0].score < 60  # the model's single ɑːɹ token isn't there


def test_a_split_sound_accepts_each_parts_alternatives():
    """The weak form of "are": /ɚ/ for both parts."""
    res = score_frames(["ɑːɹ"], [None, "ɚ", None, "ɚ", None], lang="en", cal=with_english(phone_parts=ARE))
    assert res.phoneme_scores[0].score == 100.0


def test_a_split_sound_still_needs_every_part():
    """A dropped r: the second part hears another sound, so the mean drops."""
    res = score_frames(["ɑːɹ"], [None, "ɑː", None, "ʊ", None], lang="en", cal=with_english(phone_parts=ARE))
    assert res.phoneme_scores[0].score < 60
    assert res.phoneme_scores[0].ratio == pytest.approx(-6.0, abs=0.5)  # (0 + -12) / 2


@pytest.mark.parametrize("lang", ["es", "fr", None])
def test_other_languages_never_split(lang):
    cal = with_english(phone_parts=ARE)
    res = score_frames(["ɑːɹ"], [None, "ɑː", None, "ɹ", None], lang=lang, cal=cal)
    plain = score_frames(["ɑːɹ"], [None, "ɑː", None, "ɹ", None], lang=lang, cal=with_english())
    assert res.phoneme_scores == plain.phoneme_scores


def test_phone_parts_and_their_neighbours_align_in_order():
    cal = with_english(phone_parts=ARE)
    res = score_frames(["k", "ɑːɹ", "t"], ["k", None, "ɑː", None, "ɹ", None, "t"], lang="en", cal=cal)
    assert [p.score for p in res.phoneme_scores] == [100.0, 100.0, 100.0]
    assert [p.frames for p in res.phoneme_scores] == [1, 2, 1]


def test_packaged_english_phone_parts():
    en = load_calibration().languages["en"]
    parts = en.phone_parts
    # Every token is one the model can output.
    assert all(t in VOCAB for p in parts.values() for part in p for t in part)
    # Each r-coloured vowel the records use is heard as its vowel, then r (or ɚ),
    # so a correct American "are" isn't squeezed into the rarely-output ɑːɹ token.
    for phone in ("ɑːɹ", "ɔːɹ", "oːɹ", "ɛɹ", "ɪɹ", "ʊɹ"):
        assert len(parts[phone]) == 2 and parts[phone][1][0] == "ɹ", phone
    # The weak form of "are" (/ɚ/) is accepted; a vowel alone is not.
    assert "ɚ" in parts["ɑːɹ"][0] and "ɚ" in parts["ɑːɹ"][1]
    assert "ɹ" in parts["ɚ"][0]
    assert parts["t"] == (("t", "ɾ"),)  # the American flap ("at his")
    assert load_calibration().phone_parts("ɑːɹ", "es") is None


def test_a_part_above_zero_cannot_make_up_for_a_weak_part():
    """The vowel's probability spread over its accepted tokens sums above the
    frame's best token; capped at 0, it can't lift a weak r."""
    cal = with_english(phone_parts=ARE)
    scorer = GopScorer.__new__(GopScorer)
    scorer._vocab = VOCAB
    scorer._groups = _variant_groups(str(DEFAULT_VOCAB_PATH))
    scorer._cal = cal
    logits = np.full((5, len(VOCAB)), -12.0)
    logits[[0, 2, 4], 0] = 0.0
    logits[1, VOCAB["ɑː"]] = logits[1, VOCAB["ɚ"]] = 0.0  # spread over accepted tokens
    logits[3, VOCAB["ʊ"]] = 0.0
    logits[3, VOCAB["ɹ"]] = -4.0  # weak r
    scorer._frame_logprobs = lambda _: (log_softmax(logits), 1.0)
    record = {"phones": ["ɑːɹ"], "ids": [VOCAB["ɑːɹ"]], "words": [{"start": 0, "len": 1}], "lang": "en"}
    res = scorer.score("unused.wav", record)
    assert res.phoneme_scores[0].ratio == pytest.approx(-2.0, abs=0.05)  # (0 + -4) / 2


def test_mode_scorer_refuses_records_with_phone_parts():
    from jingo_engine.gop_sa import ModeScorer
    scorer = GopScorer.__new__(GopScorer)
    scorer._cal = with_english(phone_parts=ARE)
    record = {"phones": ["ɑːɹ"], "ids": [VOCAB["ɑːɹ"]], "lang": "en"}
    with pytest.raises(ValueError, match="phone_parts"):
        ModeScorer(scorer).ratios("unused.wav", record)
