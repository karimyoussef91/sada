# Demo dataset: steps taken

Task: Notion card "Demo dataset with realistic stories" (Data, Week 1).

## Completed

1. Reviewed the Notion card against `mvp-plan-en.md`. The card had a one-line
   description and a blank body, and its status said `Implementation` although no
   seed code existed. The card also lacked the six-month period, the three planted
   incidents, the ground-truth file, the sample-data labeling and the `make demo`
   criterion.
2. Updated the Notion card: status set to `To do`, and the body now holds the
   scope, the three incidents, eight sub-tasks and the done criterion.
3. Moved `copilot-steps.md` to `docs/copilot-steps/copilot_steps_env_setup.md`
   with `git mv`, and created this file next to it.
4. Added the database migration setup under `core/` (`alembic.ini`, `migrations/env.py`,
   `script.py.mako`). It lives in `core/` because Compose already bind-mounts that folder.
5. Wrote migration `0001_core_schema.py` for `brands`, `branches`, `sources`,
   `branch_sources` and `reviews`. Choices made so new sources stay cheap:
   - `sources.kind` is plain text, not an enum, so a new source is a new row.
   - `reviews` has `UNIQUE (source_id, external_id)` and `UNIQUE (content_hash)`.
   - `branch_sources` stores each branch's identifier per source (place ID, restaurant URL).
   - `rating` is normalized to 1-5 and nullable, with `rating_raw` and `rating_scale` kept.
   - `raw_payload jsonb` holds source-specific fields.
   - `is_synthetic` marks seed rows as sample data (an addition to the plan's schema).
6. Applied the migration against the running database, reverted it, and applied it
   again. All three steps succeeded.
7. Wrote `data/seed/spec.yaml` (entities, review counts, source, dialect and aspect
   mixes, fixed seed) and `data/seed/ground_truth.yaml` (the three incidents).
   Branch review counts sum to 3,000.
8. Added `tests/test_seed_spec.py` (6 tests) that checks the totals, that shares sum
   to one, that incident branches exist, that change dates match the start weeks, and
   that exactly one noise case exists. Added a `make migrate` target.
9. Ran `pytest` (7 passed) and `ruff` (clean).
10. Drafted the first batch of the review text bank in `data/seed/text_bank/egyptian.yaml`
    and `gulf.yaml`: delivery and taste, positive and negative, with sarcastic, Franco-Arabic
    and mixed Arabic/English examples. Each file is marked `review_status: draft` and needs a
    native-speaker review before the generator relies on it.
11. Added `tests/test_text_bank.py`: dialect matches the filename, aspects and polarities are
    valid, no duplicate texts, and sarcasm appears only on negative snippets. 16 tests pass.
12. Extended `egyptian.yaml` (68 snippets) and `gulf.yaml` (62 snippets) to all six aspects.
    Added price, cleanliness, service and waiting time, each positive and negative, with
    sarcastic examples. `waiting_time` means waiting in the restaurant, since delivery has
    its own aspect. Tests, `ruff` and the escape check all pass.
13. Drafted `msa.yaml` (42), `franco_arabic.yaml` (53) and `mixed.yaml` (49) covering all six
    aspects. The text bank now holds 274 snippets across five dialects. Franco-Arabic and
    mixed snippets carry a `region` tag (`cairo` or `riyadh`) so the generator can match
    Egyptian or Gulf wording to the branch city.
14. Extended `tests/test_text_bank.py` (36 tests pass): MSA has no Latin letters,
    Franco-Arabic has no Arabic letters, mixed uses both scripts, and every aspect and
    polarity is covered for each city in every file. `ruff` is clean.
15. Wrote the generator, `data/seed/generate.py` (`python -m data.seed.generate`). Each branch
    has its own seeded random generator, so output is deterministic and branches are independent.
    Per review it draws week, source, dialect, aspect and polarity, then composes the text from
    the bank (20% mention a second aspect, 25% get an emoji, 10% get a spelling typo). It writes
    `data/seed/reviews.jsonl` with the fields the loader needs, `is_synthetic: true`, and the
    labels used to generate each review under `raw_payload.seed_labels`. Analysis code must not
    read those labels. They exist for the ABSA eval.
16. Measured the incidents on the first output. Maadi dropped only about 0.44 and the competitor
    drifted, so I tuned the ground truth and spec: Google mention and negative rates for Maadi
    raised, Olaya's taste ramp strengthened (mention 0.25 to 0.45, negative 0.12 to 0.60), noise
    branch jitter replaced `weekly_rating_sd`, review counts rebalanced (Nasr City 540, Zamalek
    490, Al Malqa 400, Smash Alley 450), and `sarcasm_share_of_negative` raised to 0.15
    (15 sarcastic reviews became 51). Totals still sum to 3,000.
17. Added `tests/test_seed_generator.py` (14 tests). It checks determinism, that the committed
    `reviews.jsonl` matches the generator, counts, unique IDs and hashes, Talabat only in Cairo,
    source and dialect mix, script per dialect, sarcasm, and the incident signals: Maadi drop of
    at least the ground-truth minimum with delivery complaints concentrated on Talabat, other
    Cairo branches flat, Olaya gradual taste decline, competitor stable, and no trend in the noise
    branch. 50 tests pass, `ruff` is clean.
18. Wrote the loader, `data/seed/load.py` (`python -m data.seed.load [--reset]`). It upserts
    brands, branches and sources, then inserts reviews in batches of 500 with
    `ON CONFLICT DO NOTHING`, so rerunning adds nothing. `--reset` deletes only rows with
    `is_synthetic` first, for use after regenerating the file. The core `load()` function takes a
    connection so tests can run it in a rolled-back transaction.
19. The loader does not write `branch_sources` for seed data. A placeholder reference could
    later be mistaken for a real Google Maps or Talabat identifier by a connector.
20. Added `tests/test_seed_loader.py` (5 tests, using the real database inside a transaction
    that is rolled back): all 3,000 reviews and entities load, per-branch counts match the spec,
    fields are stored correctly, loading twice adds nothing, `--reset` replaces stale sample rows,
    and `--reset` keeps non-sample reviews. 55 tests pass in total.
21. Added the `make demo` target (`up`, then `migrate`, then the loader) and a "Demo data"
    section in `README.md` that says the data is fictional. `make` and `docker` are not
    available inside the dev container, so I ran the same steps directly: migrate, load twice
    (3,000 inserted, then 0), and checked the database (3,000 distinct hashes, 6 branches, 2,358
    Google Maps and 642 Talabat reviews). `make demo` itself still needs a run on the host.

## Measured result

| Branch | Weeks 1-7 | Weeks 18-24 |
|---|---|---|
| Maadi | 4.11 | 3.58 (drop of about 0.58 after week 18) |
| Olaya (Burger El-Hara) | 4.22 | 3.74 in weeks 19-24 (gradual) |
| Olaya (Smash Alley) | 4.22 | 4.10 (stable) |
| Nasr City, Zamalek, Al Malqa | about 4.1 to 4.3 | no matching drop |

Maadi delivery complaints as a share of reviews, before and after week 18: Talabat 11% to 68%,
Google Maps 2% to 9%.

## Known limits

- Only 1,350 of 3,000 review texts are distinct, and the most repeated text appears 30 times. The
  bank has 274 snippets. More positive snippets, or a richer composer, would reduce repetition.

## Decisions

- Brand "Burger El-Hara" has 3 Cairo branches (Maadi, Nasr City, Zamalek) and 2
  Riyadh branches (Olaya, Al Malqa). The competitor "Smash Alley" has one branch in Olaya.
- Talabat is modeled for Cairo only, since the demo story needs it there.
- The noise branch is Zamalek.
- Ground truth separates the simulated background event (a delivery company or
  supplier change) from what reviews can show. The evals should only expect findings
  the reviews support.
- Seed dates: week 1 starts 2026-06-15, so week 18 starts 2026-10-12 and week 8
  starts 2026-08-03.

## Remaining

- Run `make demo` on the host and confirm it ends with 3,000 reviews.
- Mark the text bank files `review_status: reviewed`.
