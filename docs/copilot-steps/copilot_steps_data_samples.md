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

- Native-speaker review of the added price, cleanliness, service and waiting-time snippets,
  and of the MSA, Franco-Arabic and mixed files.
- Generator-side variation (openers, emoji, spelling mistakes) so repeated snippets differ.
- Generator with a fixed seed, writing JSONL.
- Idempotent loader (`ON CONFLICT (content_hash) DO NOTHING`).
- `make demo` target.
- Tests for counts, determinism, dialect and source mix, incident signals and loader idempotency.
- README note that the data is fictional sample data.
