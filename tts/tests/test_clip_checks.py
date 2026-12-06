"""The "Hear it" clip checks (scripts/check_clips.py) and the onset trim in
scripts/render_clips.py, on synthetic signals: a sine stands in for a voiced
sound, white noise for an s/f hiss."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from check_clips import starts_with_hiss, voiced_lead_in, words  # noqa: E402
from render_clips import trim_onset  # noqa: E402

SR = 24000
RNG = np.random.default_rng(0)


def silence(s):
    return np.zeros(int(SR * s), dtype=np.float32)


def voiced(s):
    t = np.arange(int(SR * s)) / SR
    return (0.3 * np.sin(2 * np.pi * 180 * t)).astype(np.float32)


def hiss(s):
    return (0.1 * RNG.standard_normal(int(SR * s))).astype(np.float32)


def test_finds_a_vowel_added_before_the_hiss():
    clip = np.concatenate([silence(0.1), voiced(0.08), hiss(0.12), voiced(0.2)])
    start, hiss_start = voiced_lead_in(clip, SR)
    assert abs(start - 0.1) < 0.011
    assert abs(hiss_start - 0.18) < 0.011


def test_clean_opening_hiss_passes():
    clip = np.concatenate([silence(0.1), hiss(0.12), voiced(0.2)])
    assert voiced_lead_in(clip, SR) is None


def test_soft_onset_under_40_ms_passes():
    clip = np.concatenate([silence(0.1), voiced(0.02), hiss(0.12), voiced(0.2)])
    assert voiced_lead_in(clip, SR) is None


def test_trim_onset_starts_the_clip_at_the_hiss():
    clip = np.concatenate([silence(0.1), voiced(0.08), hiss(0.12), voiced(0.2)])
    trimmed = trim_onset(clip, SR)
    assert voiced_lead_in(trimmed, SR) is None
    assert abs(len(trimmed) / SR - 0.32) < 0.011
    assert trimmed[0] == 0.0  # faded in, so the cut can't click


def test_trim_onset_leaves_a_clean_clip_alone():
    clip = np.concatenate([silence(0.1), hiss(0.12), voiced(0.2)])
    assert trim_onset(clip, SR) is None


def test_only_prompts_opening_with_s_or_f_are_checked():
    assert starts_with_hiss("sleeps")
    assert starts_with_hiss("She is young.")
    assert starts_with_hiss("fixes")
    assert not starts_with_hiss("They’re smart.")
    assert not starts_with_hiss("running")


def test_words_ignore_case_punctuation_and_curly_apostrophes():
    assert words("They’re smart.") == words("they're smart")
