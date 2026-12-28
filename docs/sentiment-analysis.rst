Sentiment Analysis
==================

Sada supports Anthropic and Gemini through a shared ``SentimentAnalyzer``
interface. Configure ``LLM_PROVIDER``, ``ABSA_MODEL``, and the corresponding
server-side provider key (``ANTHROPIC_API_KEY`` or ``GEMINI_API_KEY``) in
``.env``. Check provider availability, pricing, and data-handling terms before
sending review text. Analysis sends selected review text and IDs to the
configured provider.

Explicit analysis
-----------------

After migrations and review loading, explicitly select review IDs:

.. code-block:: bash

   docker compose -f infra/docker-compose.yml exec api \
     python -m analysis.run --review-id 1 --review-id 2

Each provider call accepts at most 20 reviews. Results are versioned by
analyzer, model, and prompt. Re-running the same version skips already analyzed
reviews. Aspect evidence spans must be exact, nonempty substrings of the source
review. If Gemini returns duplicate aspects or non-exact evidence, the adapter
retries only the affected reviews once; invalid corrected evidence is rejected.
Correction calls may incur additional charges.

Queue-based workflow
--------------------

New imported reviews enter a transactional outbox and are analyzed by the
Redis Streams worker when a provider is configured. Seed reviews remain offline
unless explicitly submitted for analysis. Without provider credentials, jobs
wait for an analyzer. For a live one-review smoke test using the worker and
fictional input, follow the procedure below.

One-review worker smoke test
----------------------------

This procedure sends one fictional review to the configured provider and may
consume quota. Keep it to one row when minimizing usage.

1. In the project-root ``.env``, configure one provider and an available model:

   .. code-block:: ini

      LLM_PROVIDER=gemini
      ABSA_MODEL=<available-gemini-model-id>
      GEMINI_API_KEY=<your-key>

   For Anthropic, use ``LLM_PROVIDER=anthropic``, an available Anthropic model
   in ``ABSA_MODEL``, and ``ANTHROPIC_API_KEY``. Never commit or share keys.

2. Run ``make demo`` to start services, apply migrations, and load the fictional
   seed branches. Seed loading does not queue those reviews for analysis.

3. Find the Maadi branch ID:

   .. code-block:: bash

      docker compose -f infra/docker-compose.yml exec -T db \
        psql -U sada -d sada -Atc "SELECT id FROM branches WHERE name = 'Maadi' LIMIT 1;"

4. Upload the one-row fixture, replacing ``BRANCH_ID`` with the returned ID:

   .. code-block:: bash

      curl -sS -X POST http://localhost:8000/imports/reviews \
        -F 'file=@data/examples/review_one.csv' \
        -F 'branch_id=BRANCH_ID' -F 'source=csv'

   Expect ``inserted: 1`` and ``queued: 1``. Re-uploading is deduplicated and
   does not enqueue another analysis.

5. Check worker logs for ``published: 1`` and ``analyzed: 1``:

   .. code-block:: bash

      docker compose -f infra/docker-compose.yml logs --tail=50 worker

6. Inspect stored analysis and aspect evidence:

   .. code-block:: bash

      docker compose -f infra/docker-compose.yml exec -T db psql -U sada -d sada -c "
        SELECT r.id, a.model, a.overall_sentiment, a.dialect, a.is_sarcastic,
               p.aspect, p.polarity, p.intensity, p.evidence_span
        FROM reviews r
        JOIN sources s ON s.id = r.source_id
        JOIN review_analysis a ON a.review_id = r.id
        LEFT JOIN review_aspects p ON p.analysis_id = a.id
        WHERE s.kind = 'csv' AND r.text = 'الأكل لذيذ والتوصيل بطيء'
        ORDER BY a.created_at DESC, p.aspect;"

   Verify each evidence span exactly matches the review. The direct analysis
   CLI bypasses the queue and does not test this end-to-end workflow.

Demo report sample
------------------

The incident-focused demo chooses 100 eligible fictional seed reviews and sends
five calls of 20: Maadi delivery baseline and incident windows, Olaya taste
baseline and late windows, then a control batch split between Zamalek and Smash
Alley. Selection uses branch, period, and seed aspect tags, not source or
polarity. Seed tags determine eligibility only; the provider generates saved
analysis.

Preview without provider calls, then run explicitly:

.. code-block:: bash

   docker compose -f infra/docker-compose.yml exec api python -m analysis.demo_analysis --plan
   docker compose -f infra/docker-compose.yml exec api python -m analysis.demo_analysis

The plan fails before provider calls if a cohort cannot fill its sample. The
live run sends 100 review texts and may incur charges. If interrupted after
some batches, preview and resume with the same analyzer, model, and prompt:

.. code-block:: bash

   docker compose -f infra/docker-compose.yml exec api \
     python -m analysis.demo_analysis --resume --plan
   docker compose -f infra/docker-compose.yml exec api \
     python -m analysis.demo_analysis --resume

Resume reuses saved cohort results and fills the remaining slots. The original
sample selection is not persisted, so the reconstructed sample can differ.

Adding analyzers
----------------

Implement the shared ``SentimentAnalyzer`` protocol in ``analysis/absa.py`` and
install a trusted package exposing a ``sada.sentiment_analyzers`` entry point
named for the ``LLM_PROVIDER`` value. An overall-only classifier must return
``aspects=None`` rather than an empty list. CAMeLBERT is not installed or
implemented.