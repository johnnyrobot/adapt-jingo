# Johnny Lingo Pronunciation Engine Notice

`johnnylingo-jingo` is a provisional pronunciation-learning SDK. It is not a
clinical, academic, hiring, certification, or high-stakes assessment tool.

The package ships calibration and vocabulary JSON assets, but it does not ship
the CTranslate2 acoustic model. Host applications must provide and verify that
external model artifact before enabling acoustic pronunciation scoring.

Default calibration remains `provisional: true`. Thresholds are
channel-sensitive. Spanish and French have not been validated against human
tutor labels. English settings (`languages.en`) were fitted and checked against
expert ratings of adult Mandarin-speaking learners recorded on phones
(speechocean762, CC BY 4.0); other first languages, children and other
microphones are not validated.
