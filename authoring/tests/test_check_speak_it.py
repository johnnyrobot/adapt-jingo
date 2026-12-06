"""The word colouring check_speak_it.py uses must match the widget's."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import check_speak_it as c  # noqa: E402

PACKS = Path(__file__).resolve().parent.parent / "packs"


def phone(score, reliable=True, abstain=False):
    return {"score": score, "reliable": reliable, "abstain": abstain}


RESPONSE = {
    "phoneme_scores": [phone(90), phone(20), phone(100), phone(0, abstain=True),
                       phone(65), phone(None)],
    "words": [{"text": "I am", "start": 0, "len": 2},
              {"text": "happy", "start": 2, "len": 2},
              {"text": "now", "start": 4, "len": 1},
              {"text": "here", "start": 5, "len": 1}],
}


def test_bands_use_the_widget_thresholds():
    assert c.band(75) == c.GOOD and c.band(74.9) == c.OK
    assert c.band(60) == c.OK and c.band(59.9) == c.BAD


def test_word_band_averages_only_judged_sounds():
    bands = {w: (b, avg) for w, b, avg in c.word_bands(RESPONSE)}
    assert bands["I am"] == (c.BAD, 55)          # (90 + 20) / 2
    assert bands["happy"] == (c.GOOD, 100)       # the abstained 0 is ignored
    assert bands["now"] == (c.OK, 65)
    assert bands["here"] == (c.NA, None)         # nothing judged: grey


def test_red_words_and_target_lookup():
    assert c.red_words(RESPONSE) == ["I am"]
    assert c.target_band(RESPONSE, "now") == (c.OK, 65)
    with pytest.raises(KeyError):
        c.target_band(RESPONSE, "am")


def test_every_error_case_names_a_drill_and_a_word_in_its_prompt():
    drills = dict(c.read_tsv(PACKS / "en-explorations-1.tsv", 2))
    for ex_id, target, kind, said, why in c.read_tsv(PACKS / "en-explorations-1.speak-checks.tsv", 5):
        assert ex_id in drills
        assert kind in ("text", "ph")
        assert target.lower() in drills[ex_id].lower(), (ex_id, target)
        assert said and why
