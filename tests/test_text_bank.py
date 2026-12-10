from pathlib import Path

import pytest
import yaml

SEED_DIR = Path(__file__).parent.parent / "data" / "seed"
BANK_FILES = sorted((SEED_DIR / "text_bank").glob("*.yaml"))
POLARITIES = {"positive", "negative"}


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


@pytest.mark.parametrize("path", BANK_FILES, ids=lambda p: p.stem)
def test_no_duplicate_texts(path):
    texts = [s["text"] for s in load(path)["snippets"]]
    assert len(texts) == len(set(texts))


@pytest.mark.parametrize("path", BANK_FILES, ids=lambda p: p.stem)
def test_sarcasm_is_only_marked_on_negative(path):
    for snippet in load(path)["snippets"]:
        if snippet.get("sarcastic"):
            assert snippet["polarity"] == "negative"
