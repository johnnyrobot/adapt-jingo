# jingo_engine — portable pronunciation-scoring engine

`jingo_engine` is a per-phoneme Goodness-of-Pronunciation (GOP) scoring engine
for language-learning applications. Scoring runs over a CTranslate2 wav2vec2
phone-CTC model — **torch-free at runtime** (just `numpy` + `ctranslate2`),
fully offline on CPU. Spanish and French are calibrated today, and English has
its own settings fitted on expert-rated learner speech (see "English
calibration" below); the mechanics are language-agnostic given a phone-CTC model
and a G2P front end.

License: **MIT** (see `LICENSE`).

## Install

```sh
pip install ./engine
```

## Quickstart

```python
from jingo_engine import Engine, EngineConfig

engine = Engine(EngineConfig(model_dir="models/wav2vec2-xlsr-53-espeak-ct2"))
payload = engine.score("attempt.wav", record)   # 16 kHz mono PCM wav
print(payload["overall"], payload["weak_tags"])
```

`record` is a **phonetics record** — the canonical phone sequence the audio is
scored against:

```python
{"lang": "es", "phones": ["b", "o", "l", "a"], "ids": [54, 27, 31, 5],
 "words": [{"start": 0, "len": 4, "phones": [...]}]}   # word spans optional
```

`lang` picks that language's settings from the calibration file (see below); a
record without it is scored with the global settings.

## Model asset — not bundled

The acoustic model (`facebook/wav2vec2-xlsr-53-espeak-cv-ft`, Apache-2.0,
converted to CTranslate2 int8) is **not** bundled with this package. Point
`EngineConfig.model_dir` at a local conversion of that model. See
[`../model/README.md`](../model/README.md) for how to obtain/convert it.

## English calibration

English has its own settings under `languages.en` in the calibration file;
Spanish and French have no entry and are scored exactly as before. The English
settings are fitted on speechocean762 (Zhang et al., Interspeech 2021, CC BY
4.0): adult learners, all Mandarin L1, each sound rated 0-2 by five experts.
They are fitted on the 67 train-split speakers and checked on the 61 test-split
speakers.

- **Shifts.** A sound the model finds hard (schwa, flap t, th) gets its raw GOP
  ratio raised before the shared curve, so it isn't marked down when experts
  rated it correct. Shifts are never negative, so a perfect sound still scores
  100.
- **R-coloured vowels are scored as their parts** (`phone_parts`, v1.5). The
  model almost never outputs espeak's single ɑːɹ token: it hears ɑː, then ɹ. So
  ɑːɹ, ɔːɹ, oːɹ, ɛɹ, ɪɹ, ʊɹ and aɪɚ are aligned and scored as vowel then r, and
  the sound's ratio is the mean of the two. The r must be heard (ɹ or ɚ), so a
  dropped r still scores low; "are" also accepts its weak form /ɚ/. t accepts
  the flap ɾ ("at his"). These sounds get no shift: the corpus's reference is
  non-rhotic, so fitted shifts would in effect accept non-rhotic vowels.
- **Which sounds are judged.** The Spanish/French skip rules don't apply: they
  skipped 26% of English sounds, including z, so /z/ said as /s/ was never
  caught. English skips ᵻ (the -es vowel), whose correct and wrong instances
  the model can't tell apart (AUC 0.68), and ɜː, which was already skipped. No
  English sound is skipped for its band; every one gets the default band.
- **Results on held-out speakers**, words coloured as the ADAPT widget does:
  - Words the experts rated correct, shown red: 20.2% → 12.0%.
  - The same words, shown red or amber: 28.3% → 20.6%.
  - Words with an expert-marked error, shown red or amber: 80.3% → 79.7%. The
    95% range over speakers is −3.2 to +2.0 points, so there is no measurable
    change.
- **v1.5 (`phone_parts`) on the same speakers:** words rated correct shown red
  12.0% → 10.4% (95% range over speakers −1.9 to −1.4 points); marked errors
  shown red or amber 79.7% → 78.2% (−2.9 to −0.4 points), almost all on words
  with an r-coloured vowel (65 → 57 of 74 caught), while correct words with one
  shown red fall from 205 to 89 of 618. A correct American "are" now scores as
  correct, as the owner asked; a non-rhotic "are" is marked.
- **Added vowels** (`extra_vowel`, v1.6). A vowel the learner adds
  ("eschool", "bigu") falls in a gap between the record's sounds, which isn't
  scored. Where the alignment leaves a gap and the model is at least 90% sure
  it hears a vowel that neither neighbouring sound accepts, and neither
  neighbour is a reduced vowel (ə ɐ ᵻ ɚ: a full form such as "to" said /tuː/
  spills a full vowel there), the word that gap
  belongs to is lowered to an average of 70 (amber) if it was green; an amber
  or red word keeps its scores. The flag is in the engine payload's
  `word_scores`; the service passes on only the sounds, so learners see the
  colour. Measured with `scripts/extra_vowel_eval.py`,
  words coloured as the widget does:
  - One-vowel insertions in 174 synthetic drill clips, word not green:
    1.7% → 52.3%. In 1 of the 174 a different, correct word was also
    flagged (11 before the reduced-vowel rule).
  - Clean native drill clips (1,176 words): unchanged, 32 not green.
  - speechocean762 test speakers (181 utterances whose words pair one to one
    with the record's; 59 where espeak merged words are left out): words
    rated 10 (perfect) shown red or amber 23.3% → 28.2%; words rated below
    10, 71.0% → 77.2%. No word turns red: a lowered word averages 70.
- **Known gaps.** About half of added vowels are still missed, and a vowel
  swapped for another can also be reported as added. th
  said as d is accepted (the global ð/d class). th said as t is forgiven more
  often than before.

`scripts/english_calibration.py` reproduces the fit: it picks the settings on
the train split and prints the held-out numbers and their range over speakers.

## Accuracy disclaimer

This engine is **provisional**: scoring payloads carry `"provisional": true`.
Spanish and French calibration is unvalidated against human tutor ratings;
English is checked against expert ratings of Mandarin-L1 adults only. All of it
is channel-sensitive (close-mic vs. far-field). **This is not a clinical,
academic, hiring, certification, or high-stakes assessment tool** — see
`NOTICE.md` and `THIRD_PARTY_NOTICES.md` for the full disclaimers and
third-party licensing notes.
