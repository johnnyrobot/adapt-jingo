"""Word-text labelling for phonetics records.

espeak sometimes joins neighbouring words into one span: English "I am" comes
back as one word, aɪɐm. Without text on every span the scorer sends no word
spans and the UI falls back to raw per-sound chips, so a merged span is
labelled with the words it covers instead of dropping the text for the whole
record.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import gen_word_records as gwr  # noqa: E402

# Isolated pronunciations a fake G2P returns for single tokens.
ISOLATED = {
    "I": [["aɪ"]],
    "am": [["æ", "m"]],
    "a": [["ɐ"]],
    "student": [["s", "t", "uː", "d", "ə", "n", "t"]],
    "happy": [["h", "æ", "p", "i"]],
    "Tigers": [["t", "aɪ", "ɡ", "ɚ", "z"]],
    "aren’t": [["ɑːɹ", "n", "t"]],
    "blue": [["b", "l", "uː"]],
}


def fake_g2p(text, lang_code):
    return ISOLATED[text]


def spans_for(words):
    spans, cursor = [], 0
    for w in words:
        spans.append({"start": cursor, "len": len(w), "phones": w})
        cursor += len(w)
    return spans


def test_equal_counts_zip_one_to_one():
    spans = spans_for([["aɪ"], ["æ", "m"], ["h", "æ", "p", "i"]])
    out = gwr._attach_word_text("I am happy.", spans, "en-us", fake_g2p)
    assert [s["text"] for s in out] == ["I", "am", "happy"]


def test_merged_span_is_labelled_with_the_words_it_covers():
    spans = spans_for([["aɪ", "ɐ", "m"], ["h", "æ", "p", "i"]])
    out = gwr._attach_word_text("I am happy.", spans, "en-us", fake_g2p)
    assert [s["text"] for s in out] == ["I am", "happy"]
    assert [(s["start"], s["len"]) for s in out] == [(0, 3), (3, 4)]


def test_merge_in_the_middle_keeps_later_words_aligned():
    spans = spans_for([["aɪ", "ɐ", "m"], ["ɐ"], ["s", "t", "uː", "d", "ə", "n", "t"]])
    out = gwr._attach_word_text("I am a student.", spans, "en-us", fake_g2p)
    assert [s["text"] for s in out] == ["I am", "a", "student"]


def test_curly_apostrophe_stays_inside_the_word():
    spans = spans_for([["t", "aɪ", "ɡ", "ɚ", "z"], ["ɑːɹ", "n", "t"], ["b", "l", "uː"]])
    out = gwr._attach_word_text("Tigers aren’t blue.", spans, "en-us", fake_g2p)
    assert [s["text"] for s in out] == ["Tigers", "aren’t", "blue"]


def test_lengths_that_do_not_fit_leave_text_off():
    # Two spans for three tokens, but no grouping matches the span lengths.
    spans = spans_for([["aɪ"], ["x", "x", "x", "x", "x", "x", "x", "x"]])
    out = gwr._attach_word_text("I am happy.", spans, "en-us", fake_g2p)
    assert all("text" not in s for s in out)


def test_mismatch_without_g2p_leaves_text_off():
    spans = spans_for([["aɪ", "ɐ", "m"], ["h", "æ", "p", "i"]])
    out = gwr._attach_word_text("I am happy.", spans)
    assert all("text" not in s for s in out)
