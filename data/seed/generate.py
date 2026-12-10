"""Generate the reproducible fictional seed reviews: python -m data.seed.generate"""

import argparse
import hashlib
import json
import random
import re
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import yaml

SEED_DIR = Path(__file__).parent
DEFAULT_OUTPUT = SEED_DIR / "reviews.jsonl"

REGIONS = {"Cairo": "cairo", "Riyadh": "riyadh"}
RATING_POSITIVE = {5: 0.62, 4: 0.30, 3: 0.08}
RATING_NEGATIVE = {1: 0.35, 2: 0.40, 3: 0.25}
EMOJI_POSITIVE = ["👍", "😍", "🔥", "❤️", "👌"]
EMOJI_NEGATIVE = ["😡", "😤", "👎", "😞", "🤮"]
ARABIC_SPELLING = {"ة": "ه", "ى": "ي", "أ": "ا", "إ": "ا", "ؤ": "و"}
ARABIC = re.compile(r"[\u0600-\u06FF]")
LATIN = re.compile(r"[A-Za-z]")


def load_inputs() -> tuple[dict, dict, dict[str, list[dict]]]:
    spec = yaml.safe_load((SEED_DIR / "spec.yaml").read_text(encoding="utf-8"))
    truth = yaml.safe_load((SEED_DIR / "ground_truth.yaml").read_text(encoding="utf-8"))
    bank = {}
    for path in sorted((SEED_DIR / "text_bank").glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        bank[data["dialect"]] = data["snippets"]
    return spec, truth, bank


def slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def weighted(rng: random.Random, weights: dict):
    return rng.choices(list(weights), weights=list(weights.values()))[0]


def lerp(start: float, end: float, t: float) -> float:
    return start + (end - start) * t


def incident_effect(incident: dict | None, week: int, source: str, weeks: int) -> dict | None:
    """Return the incident's aspect, mention rate and negative rate for this review, if active."""
    if incident is None or "start_week" not in incident or week < incident["start_week"]:
        return None
    sim = incident["simulation"]
    if incident["kind"] == "sudden_drop":
        if source not in sim["mention_rate_by_source"]:
            return None
        return {
            "aspect": sim["aspect"],
            "mention_rate": sim["mention_rate_by_source"][source],
            "negative_rate": sim["negative_rate_by_source"][source],
        }
    t = (week - incident["start_week"]) / (weeks - incident["start_week"])
    return {
        "aspect": sim["aspect"],
        "mention_rate": lerp(sim["mention_rate_start"], sim["mention_rate_end"], t),
        "negative_rate": lerp(sim["negative_rate_start"], sim["negative_rate_end"], t),
    }


def aspect_weights(base: dict, aspect: str, mention_rate: float) -> dict:
    """Give one aspect a fixed mention rate and share the rest among the others."""
    others = {a: w for a, w in base.items() if a != aspect}
    scale = (1 - mention_rate) / sum(others.values())
    return {**{a: w * scale for a, w in others.items()}, aspect: mention_rate}


def pick_snippet(
    snippets: list[dict], aspect: str, negative: bool, region: str, sarcasm_share: float, rng
) -> dict:
    polarity = "negative" if negative else "positive"
    matches = [
        s
        for s in snippets
        if s["aspect"] == aspect and s["polarity"] == polarity and s.get("region", region) == region
    ]
    sarcastic = [s for s in matches if s.get("sarcastic")]
    plain = [s for s in matches if not s.get("sarcastic")]
    if negative and sarcastic and rng.random() < sarcasm_share:
        return rng.choice(sarcastic)
    return rng.choice(plain or matches)


def join_sentences(parts: list[str]) -> str:
    text = parts[0]
    for part in parts[1:]:
        separator = " " if ord(text[-1]) > 0x2000 or text.endswith(".") else ". "
        text = text + separator + part
    return text


def add_typo(text: str, rng: random.Random) -> str:
    if ARABIC.search(text):
        positions = [i for i, ch in enumerate(text) if ch in ARABIC_SPELLING]
        if positions:
            i = rng.choice(positions)
            return text[:i] + ARABIC_SPELLING[text[i]] + text[i + 1 :]
    positions = [i for i, ch in enumerate(text) if ch.isascii() and ch.isalpha()]
    if positions:
        i = rng.choice(positions)
        return text[: i + 1] + text[i] + text[i + 1 :]
    return text


def detect_language(text: str) -> str:
    if ARABIC.search(text):
        return "mixed" if LATIN.search(text) else "ar"
    return "ar-Latn"


def generate_branch(spec: dict, incident: dict | None, bank: dict, branch: dict) -> list[dict]:
    rng = random.Random(f"{spec['seed']}-{branch['brand']}-{branch['name']}")
    city, region = branch["city"], REGIONS[branch["city"]]
    weeks = spec["period"]["weeks"]
    start = date.fromisoformat(spec["period"]["start"])
    base_negative = spec["baseline_negative_rate"]

    multipliers = dict.fromkeys(range(1, weeks + 1), 1.0)
    if incident and incident["kind"] == "noise":
        jitter = incident["simulation"]["weekly_negative_rate_jitter"]
        multipliers = {w: max(0.2, rng.gauss(1, jitter)) for w in multipliers}

    rows = []
    for index in range(branch["reviews"]):
        week = rng.randint(1, weeks)
        source = weighted(rng, spec["source_share"][city])
        dialect = weighted(rng, spec["dialect_share"][city])
        effect = incident_effect(incident, week, source, weeks)

        shares = spec["aspect_share"][source]
        if effect:
            shares = aspect_weights(shares, effect["aspect"], effect["mention_rate"])
        aspect = weighted(rng, shares)
        if effect and aspect == effect["aspect"]:
            negative_rate = effect["negative_rate"]
        else:
            negative_rate = min(1.0, base_negative[aspect] * multipliers[week])
        mentions = [(aspect, rng.random() < negative_rate)]

        if rng.random() < spec["second_aspect_rate"]:
            others = {a: w for a, w in spec["aspect_share"][source].items() if a != aspect}
            second = weighted(rng, others)
            second_rate = min(1.0, base_negative[second] * multipliers[week])
            mentions.append((second, rng.random() < second_rate))

        snippets = [
            pick_snippet(bank[dialect], a, neg, region, spec["sarcasm_share_of_negative"], rng)
            for a, neg in mentions
        ]
        text = join_sentences([s["text"] for s in snippets])
        sarcastic = any(s.get("sarcastic") for s in snippets)
        any_negative = any(neg for _, neg in mentions)

        if not sarcastic and rng.random() < spec["emoji_rate"]:
            emoji = rng.choice(EMOJI_NEGATIVE if any_negative else EMOJI_POSITIVE)
            text = f"{text} {emoji}"
        if rng.random() < spec["typo_rate"]:
            text = add_typo(text, rng)

        ratings = RATING_NEGATIVE if any_negative else RATING_POSITIVE
        rating = weighted(rng, ratings)
        created = datetime.combine(
            start + timedelta(weeks=week - 1, days=rng.randint(0, 6)),
            time(rng.randint(10, 23), rng.randint(0, 59)),
            tzinfo=UTC,
        )
        external_id = f"{source}-{slug(branch['brand'])}-{slug(branch['name'])}-{index:05d}"
        digest = hashlib.sha256(f"{source}|{branch['name']}|{external_id}|{text}".encode())
        rows.append(
            {
                "external_id": external_id,
                "brand": branch["brand"],
                "branch": branch["name"],
                "city": city,
                "source": source,
                "author_hash": hashlib.sha256(f"author-{rng.getrandbits(48)}".encode()).hexdigest()[
                    :16
                ],
                "rating": rating,
                "rating_raw": str(rating),
                "rating_scale": "1-5",
                "text": text,
                "lang_detected": detect_language(text),
                "created_at": created.isoformat(),
                "content_hash": digest.hexdigest(),
                "is_synthetic": True,
                "raw_payload": {
                    "seed_labels": {
                        "dialect": dialect,
                        "aspects": [
                            {"aspect": a, "polarity": "negative" if neg else "positive"}
                            for a, neg in mentions
                        ],
                        "sarcastic": sarcastic,
                    }
                },
            }
        )
    return rows


def generate() -> list[dict]:
    spec, truth, bank = load_inputs()
    incidents = {(i["brand"], i["branch"]): i for i in truth["incidents"]}
    rows = []
    for branch in spec["branches"]:
        incident = incidents.get((branch["brand"], branch["name"]))
        rows.extend(generate_branch(spec, incident, bank, branch))
    return sorted(rows, key=lambda r: (r["created_at"], r["external_id"]))


def write_jsonl(rows: list[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    rows = generate()
    write_jsonl(rows, args.out)
    print(f"Wrote {len(rows)} fictional reviews to {args.out}")


if __name__ == "__main__":
    main()
