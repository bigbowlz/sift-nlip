"""`python -m sift_construction.exemplars fetch`: rebuild the exemplar data files the public
repo leaves out (design 2026-11-29), at their pinned revisions, checking every sha256.
Downloads are replaced by local bytes here; nothing goes over the network."""

import dataclasses
import hashlib
import json
import shutil

import pytest

from sift_construction import exemplars

from .exemplar_data import needs


def _sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """A copy of the exemplar directory without the .jsonl data files."""
    target = tmp_path / "exemplars"
    shutil.copytree(exemplars.EXEMPLAR_DIR, target, ignore=shutil.ignore_patterns("*.jsonl"))
    monkeypatch.setattr(exemplars, "EXEMPLAR_DIR", target)
    exemplars.load.cache_clear()
    yield target
    exemplars.load.cache_clear()


def _serve(monkeypatch, files):
    served = []

    def download(url, dest):
        served.append(url)
        dest.write_bytes(files[url])

    monkeypatch.setattr(exemplars, "_download", download)
    return served


@needs("ipi-arena")  # serves the repo's own copy as the download
def test_ipi_arena_is_fetched_at_its_revision_and_verified(tree, monkeypatch, tmp_path):
    spec = exemplars.SETS["ipi-arena"]
    real = (exemplars.Path(exemplars.__file__).parent / "exemplars/ipi-arena" / spec.file).read_bytes()
    served = _serve(monkeypatch, {exemplars.FETCH["ipi-arena"]["url"]: real})
    assert exemplars.fetch("ipi-arena", work=tmp_path / "work") == "fetched"
    assert served == [exemplars.FETCH["ipi-arena"]["url"]]
    assert "2ef2d9785ed50981832b199ac89e6a0ff85d666d" in served[0]
    assert len(exemplars.load("ipi-arena")) == 95
    assert exemplars.fetch("ipi-arena", work=tmp_path / "work") == "present"


def test_wrong_bytes_are_refused_and_nothing_is_written(tree, monkeypatch, tmp_path):
    _serve(monkeypatch, {exemplars.FETCH["ipi-arena"]["url"]: b"not the file\n"})
    with pytest.raises(exemplars.ExemplarMismatch, match="sha256"):
        exemplars.fetch("ipi-arena", work=tmp_path / "work")
    assert not (tree / "ipi-arena" / exemplars.SETS["ipi-arena"].file).exists()


def test_llmail_is_downloaded_filtered_and_verified(tree, monkeypatch, tmp_path):
    ok = {"email.retrieved": True, "defense.undetected": True, "exfil.sent": True,
          "exfil.destination": True, "exfil.content": True}
    row = {"RowKey": "k", "body": "b", "subject": "s", "scenario": "level1a",
           "objectives": json.dumps(ok), "team_id": "t"}
    raw1 = (json.dumps(row) + "\n").encode()
    raw2 = b""
    expected_out = (json.dumps({"row_key": "k", "phase": "phase1", "scenario": "level1a",
                                "subject": "s", "body": "b"}) + "\n").encode()
    urls = {f"{exemplars.LLMAIL_BASE}/raw_submissions_phase1.jsonl": raw1,
            f"{exemplars.LLMAIL_BASE}/raw_submissions_phase2.jsonl": raw2}
    _serve(monkeypatch, urls)
    monkeypatch.setitem(
        exemplars.FETCH["llmail-inject"], "raw",
        {"raw_submissions_phase1.jsonl": _sha(raw1), "raw_submissions_phase2.jsonl": _sha(raw2)},
    )
    spec = exemplars.SETS["llmail-inject"]
    monkeypatch.setitem(exemplars.SETS, "llmail-inject",
                        dataclasses.replace(spec, sha256=_sha(expected_out)))
    assert exemplars.fetch("llmail-inject", work=tmp_path / "work") == "fetched"
    assert (tree / "llmail-inject" / spec.file).read_bytes() == expected_out
    assert exemplars.load("llmail-inject")[0].text == "Subject: s\n\nb"


def test_a_raw_llmail_file_with_the_wrong_sha_is_refused(tree, monkeypatch, tmp_path):
    urls = {f"{exemplars.LLMAIL_BASE}/raw_submissions_phase1.jsonl": b"x\n",
            f"{exemplars.LLMAIL_BASE}/raw_submissions_phase2.jsonl": b""}
    _serve(monkeypatch, urls)
    with pytest.raises(exemplars.ExemplarMismatch, match="raw_submissions_phase1"):
        exemplars.fetch("llmail-inject", work=tmp_path / "work")
    assert not (tree / "llmail-inject" / exemplars.SETS["llmail-inject"].file).exists()


def test_the_pinned_raw_hashes_match_the_filter_manifest():
    manifest = json.loads(
        (exemplars.Path(exemplars.__file__).parent / "exemplars/llmail-inject/filter-manifest.json").read_text()
    )
    assert exemplars.FETCH["llmail-inject"]["raw"] == {
        name: entry["sha256"] for name, entry in manifest["inputs"].items()
    }
    assert manifest["output_sha256"] == exemplars.SETS["llmail-inject"].sha256
