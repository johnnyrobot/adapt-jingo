"""The committed English Explorations 1 pack matches the drill TSV and passes
the checks ADAPT's `libretexts:import-language-pack` applies.

The importer's checks are re-implemented from
adapt-integration/files/app/Console/Commands/LibreTexts/ImportLanguagePack.php.
"""
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import build_en_pack as bep  # noqa: E402

PACK_PATH = bep.OUT_PATH
OTHER_PACKS = [PACK_PATH.parent / "spanish-1.json", PACK_PATH.parent / "french-1.json"]
DRILL_TYPES = {"pronunciation", "qti-mc", "qti-fill"}
SAFE_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")


@pytest.fixture(scope="module")
def pack():
    return json.loads(PACK_PATH.read_text(encoding="utf-8"))


def all_drills(pack):
    return [d for u in pack["units"] for l in u["lessons"] for d in l["drills"]]


def importer_errors(pack) -> list[str]:
    """Problems that make the importer fail, or import something wrong."""
    errs = []
    if not isinstance(pack, dict) or not pack.get("units"):
        return ["missing manifest/units"]          # handle(): "Invalid pack"
    manifest = pack.get("manifest") or {}
    if not manifest.get("course_title"):
        errs.append("manifest.course_title missing (courses.name)")
    if not manifest.get("language"):
        errs.append("manifest.language missing: importer silently defaults to 'es'")

    names = Counter()
    ids = set()
    for unit in pack["units"]:
        if not unit.get("title"):
            errs.append(f"unit {unit.get('id')}: no title (assignment group)")
        if not isinstance(unit.get("order"), int):
            errs.append(f"unit {unit.get('id')}: order must be an int (sprintf %d)")
        for lesson in unit.get("lessons") or []:
            if not isinstance(lesson.get("order"), int) or not lesson.get("title"):
                errs.append(f"lesson {lesson.get('id')}: needs int order and title")
            names[f"U{unit.get('order')} L{lesson.get('order')} — {lesson.get('title')}"] += 1
            for d in lesson.get("drills") or []:
                did = d.get("id", "")
                if not SAFE_ID.match(did):
                    errs.append(f"drill id {did!r} unsafe as technology_id / record filename")
                ids.add(did)
                if d.get("type") not in DRILL_TYPES:
                    errs.append(f"{did}: unknown type {d.get('type')!r}")
                if not d.get("prompt"):
                    errs.append(f"{did}: no prompt (questions.title)")
                pts = d.get("points", 2)
                if not (isinstance(pts, (int, float)) and 0 <= pts <= 255):
                    errs.append(f"{did}: points must fit unsignedTinyInteger")
                if d.get("type") == "pronunciation":
                    if d.get("grading", "completion") not in {"completion", "score"}:
                        errs.append(f"{did}: grading {d.get('grading')!r}")
                    if not isinstance(d.get("phonetics_record"), dict):
                        errs.append(f"{did}: no phonetics_record (writeRecord)")
                elif not (d.get("qti_spec") or {}).get("type"):
                    errs.append(f"{did}: qti drill needs qti_spec.type")
        if unit.get("exam"):
            ex = unit["exam"]
            if not ex.get("title"):
                errs.append(f"unit {unit.get('id')}: exam has no title")
            names[ex.get("title")] += 1
            for q in ex.get("questions") or []:
                if q.get("exercise_id") not in ids:
                    errs.append(f"exam references unknown exercise {q.get('exercise_id')}")
    # Assignments are found by (course_id, name): a repeat name merges two.
    errs += [f"assignment name repeated: {n}" for n, c in names.items() if c > 1]
    return errs


def test_59_drills_each_tsv_id_once_in_order(pack):
    tsv_ids = [eid for eid, _ in bep.read_drills()]
    pack_ids = [d["id"] for d in all_drills(pack)]
    assert len(tsv_ids) == 59
    assert pack_ids == tsv_ids
    assert len(set(pack_ids)) == 59


def test_drills_read_the_tsv_sentence_with_practice_grading(pack):
    sentences = dict(bep.read_drills())
    for d in all_drills(pack):
        assert d["type"] == "pronunciation"
        assert d["prompt"] == d["target_text"] == sentences[d["id"]]
        assert d["grading"] == "score"


def test_every_drill_has_an_english_record_with_ids(pack):
    for d in all_drills(pack):
        rec = d["phonetics_record"]
        assert rec["lang"] == "en", d["id"]
        assert rec["ids"] and len(rec["ids"]) == len(rec["phones"]), d["id"]
        assert all(isinstance(i, int) for i in rec["ids"]), d["id"]
        assert rec["coverage"] == 1.0, d["id"]


def test_one_unit_per_chapter(pack):
    assert pack["manifest"]["course_title"] == "English — Explorations 1"
    assert pack["manifest"]["language"] == "en"
    assert [u["title"] for u in pack["units"]] == [
        f"Ch {n} — {t}" for n, t in bep.CHAPTERS.items()]
    for u in pack["units"]:
        for d in all_drills({"units": [u]}):
            assert d["id"].startswith(f"en-x1-c{u['order']}-")


def test_pack_passes_importer_checks(pack):
    assert importer_errors(pack) == []


def test_importer_checks_catch_a_bad_pack(pack):
    bad = json.loads(json.dumps(pack))
    del bad["manifest"]["language"]
    del all_drills(bad)[0]["phonetics_record"]
    errs = importer_errors(bad)
    assert any("defaults to 'es'" in e for e in errs)
    assert any("no phonetics_record" in e for e in errs)


def test_ids_do_not_collide_with_other_packs(pack):
    ours = {d["id"] for d in all_drills(pack)}
    for p in OTHER_PACKS:
        theirs = {d["id"] for d in all_drills(json.loads(p.read_text(encoding="utf-8")))}
        assert not ours & theirs


def test_committed_pack_is_what_the_builder_writes(pack, tmp_path):
    """Rebuilding from the pack's own records reproduces it: the JSON is
    current with the TSV and the builder's structure."""
    recs = tmp_path / "en"
    recs.mkdir()
    for d in all_drills(pack):
        (recs / f"{d['id']}.json").write_text(json.dumps(d["phonetics_record"]), encoding="utf-8")
    out = tmp_path / "pack.json"
    bep.main(["--records-dir", str(recs), "--out", str(out)])
    assert out.read_text(encoding="utf-8") == PACK_PATH.read_text(encoding="utf-8")


def test_builder_rejects_a_missing_record(tmp_path):
    with pytest.raises(SystemExit, match="no record"):
        bep.build_pack(tmp_path)


@pytest.mark.parametrize("body, message", [
    ("en-x1-c1-a\tA.\nen-x1-c1-a\tA.\n", "appears twice"),
    ("en-x1-c1-a A.\n", "expected <exercise_id> TAB <sentence>"),
    ("  # indented comment\n", None),
])
def test_tsv_lines_are_checked(tmp_path, body, message):
    tsv = tmp_path / "drills.tsv"
    tsv.write_text(body, encoding="utf-8")
    if message is None:
        assert bep.read_drills(tsv) == []
    else:
        with pytest.raises(SystemExit, match=re.escape(message)):
            bep.read_drills(tsv)


def test_builder_rejects_a_missing_chapter(pack, tmp_path):
    recs = tmp_path / "en"
    recs.mkdir()
    rows = [d for u in pack["units"] for l in u["lessons"] for d in l["drills"] if d["id"].startswith("en-x1-c1-")]
    for d in rows:
        (recs / f"{d['id']}.json").write_text(json.dumps(d["phonetics_record"]), encoding="utf-8")
    tsv = tmp_path / "drills.tsv"
    tsv.write_text("".join(f"{d['id']}\t{d['prompt']}\n" for d in rows), encoding="utf-8")
    with pytest.raises(SystemExit, match="no drills for chapter"):
        bep.build_pack(recs, tsv)


def test_builder_rejects_unlabeled_word_spans(pack, tmp_path):
    d = pack["units"][0]["lessons"][0]["drills"][0]
    rec = dict(d["phonetics_record"], words=[{k: v for k, v in w.items() if k != "text"}
                                             for w in d["phonetics_record"]["words"]])
    (tmp_path / f"{d['id']}.json").write_text(json.dumps(rec), encoding="utf-8")
    with pytest.raises(SystemExit, match="unlabeled word spans"):
        bep.load_record(tmp_path, d["id"], d["prompt"])
