import re
from pathlib import Path

import pytest
import yaml

SEED_DIR = Path(__file__).parent.parent / "data" / "seed"
BANK_FILES = sorted((SEED_DIR / "text_bank").glob("*.yaml"))
POLARITIES = {"positive", "negative"}
REGIONS = {"cairo", "riyadh"}
ARABIC = re.compile(r"[\u0600-\u06FF]")
LATIN = re.compile(r"[A-Za-z]")


@pytest.fixture(scope="module")
def aspects() -> set[str]:
    spec = yaml.safe_load((SEED_DIR / "spec.yaml").read_text())
    return set(spec["baseline_negative_rate"])


def load(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def test_bank_files_exist():
    assert BANK_FILES


@pytest.mark.parametrize("path", BANK_FILES, ids=lambda p: p.stem)
def test_dialect_matches_filename(path):
    assert load(path)["dialect"] == path.stem


@pytest.mark.parametrize("path", BANK_FILES, ids=lambda p: p.stem)
def test_snippets_are_valid(path, aspects):
    for snippet in load(path)["snippets"]:
        assert snippet["aspect"] in aspects
        assert snippet["polarity"] in POLARITIES
        assert snippet["text"].strip()
        assert snippet.get("region", "cairo") in REGIONS


@pytest.mark.parametrize("path", BANK_FILES, ids=lambda p: p.stem)
def test_no_duplicate_texts(path):
    texts = [s["text"] for s in load(path)["snippets"]]
    assert len(texts) == len(set(texts))


@pytest.mark.parametrize("path", BANK_FILES, ids=lambda p: p.stem)
def test_sarcasm_is_only_marked_on_negative(path):
    for snippet in load(path)["snippets"]:
        if snippet.get("sarcastic"):
            assert snippet["polarity"] == "negative"


def test_msa_has_no_latin_letters():
    for snippet in load(SEED_DIR / "text_bank" / "msa.yaml")["snippets"]:
        assert not LATIN.search(snippet["text"])


def test_franco_arabic_has_no_arabic_letters():
    for snippet in load(SEED_DIR / "text_bank" / "franco_arabic.yaml")["snippets"]:
        assert not ARABIC.search(snippet["text"])


def test_mixed_uses_both_scripts():
    for snippet in load(SEED_DIR / "text_bank" / "mixed.yaml")["snippets"]:
        assert ARABIC.search(snippet["text"]) and LATIN.search(snippet["text"])


@pytest.mark.parametrize("path", BANK_FILES, ids=lambda p: p.stem)
def test_every_aspect_and_polarity_is_covered_for_each_city(path, aspects):
    covered = {(s["aspect"], s["polarity"], s.get("region")) for s in load(path)["snippets"]}
    for aspect in aspects:
        for polarity in POLARITIES:
            for region in REGIONS:
                assert (aspect, polarity, region) in covered or (
                    aspect,
                    polarity,
                    None,
                ) in covered, (path.stem, aspect, polarity, region)
