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
{"phones": ["b", "o", "l", "a"], "ids": [54, 27, 31, 5],
 "words": [{"start": 0, "len": 4, "phones": [...]}]}   # word spans optional
```

## Model asset — not bundled

The acoustic model (`facebook/wav2vec2-xlsr-53-espeak-cv-ft`, Apache-2.0,
converted to CTranslate2 int8) is **not** bundled with this package. Point
`EngineConfig.model_dir` at a local conversion of that model. See
[`../model/README.md`](../model/README.md) for how to obtain/convert it.

## English calibration

English has its own settings under `languages.en` in the calibration file;
Spanish and French have no entry and are scored exactly as before. They are fitted
on speechocean762 (Zhang et al., Interspeech 2021, CC BY 4.0): adult learners,
all Mandarin L1, each sound rated 0-2 by five experts.

- **Shifts.** Each sound's raw GOP ratio is shifted before the shared curve, so
  that sounds the model finds hard (schwa, flap t, th, r-coloured vowels) are not
  marked down when experts rated them correct.
- **Which sounds are judged.** The Spanish/French skip rules don't apply: they
  skipped 26% of English sounds, including z, so /z/ said as /s/ was never
  caught. English skips only ᵻ (the -es vowel), whose correct and wrong
  instances the model can't tell apart (AUC 0.68).
- **Results on held-out speakers**, words coloured as the ADAPT widget does:
  words experts rated correct shown red 20.2% → 8.8%; words with an
  expert-marked error flagged 80.3% → 79.7% (no measurable change).
- **Known gaps.** Added sounds (an extra vowel, "eschool") are not scored. th
  said as d is accepted (the global ð/d class). th said as t is forgiven more
  often than before.

`scripts/english_calibration.py` reproduces the fit and the numbers.

## Accuracy disclaimer

This engine is **provisional**: scoring payloads carry `"provisional": true`.
Spanish and French calibration is unvalidated against human tutor ratings;
English is checked against expert ratings of Mandarin-L1 adults only. All of it
is channel-sensitive (close-mic vs. far-field). **This is not a clinical,
academic, hiring, certification, or high-stakes assessment tool** — see
`NOTICE.md` and `THIRD_PARTY_NOTICES.md` for the full disclaimers and
third-party licensing notes.
