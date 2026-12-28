Investigation Agent
===================

The bounded Investigation Agent reads shared weekly ``branch_metrics`` for
aspect-level negative ratios, then gathers exact review quotes, source splits,
branch comparisons, competitor evidence, and change points. It compares
complete Monday-to-Sunday UTC windows; arbitrary input dates expand to the
intersecting complete weeks. Weekly ratios are weighted by mention volume.

The agent ranks up to three evidence-backed hypotheses, gathers quotes in up
to two bounded re-gather attempts, and records a compact step trace. Its critic
requires a meaningful metric increase linked to a matching review quote. It
abstains when metrics, baseline windows, or quotes are insufficient. Precompute
older history with the metrics worker or a backfill before investigating.

CLI
---

Run an investigation and print its Arabic Markdown report:

.. code-block:: bash

   docker compose -f infra/docker-compose.yml exec api \
     python -m agent.run --branch-id 55 \
     --period-start 2026-10-12 --period-end 2026-11-08 --aspect delivery

The report and step trace are persisted in ``investigations``. Optional LLM
synthesis is disabled by default. When enabled with a configured Anthropic or
Gemini provider, the agent sends gathered evidence to that provider. Provider
failures, malformed responses, timeouts, and invalid citations fall back to
the deterministic critic/report.

For a one-off Gemini run, use the existing Gemini key in the API container and
pass synthesis settings for that command only:

.. code-block:: bash

   docker compose -f infra/docker-compose.yml exec \
     -e LLM_PROVIDER=gemini \
     -e INVESTIGATION_LLM_ENABLED=true \
     -e INVESTIGATION_LLM_MODEL=gemini-3.5-flash-lite \
     api python -m agent.run --branch-id 55 \
     --period-start 2026-10-12 --period-end 2026-11-08 --aspect delivery

This sends review evidence and metrics to Gemini and may incur charges. To
enable synthesis for API/dashboard investigations, set
``INVESTIGATION_LLM_ENABLED=true`` and ``INVESTIGATION_LLM_MODEL`` in ``.env``
and recreate/restart the API container. ``INVESTIGATION_LLM_MODEL`` falls back
to ``ABSA_MODEL`` when left blank. Tune ``INVESTIGATION_MAX_STEPS``,
``INVESTIGATION_MAX_REGATHERS``, ``INVESTIGATION_TIMEOUT_SECONDS``, and
``INVESTIGATION_MAX_TOKENS`` as needed.

Dashboard and API
-----------------

In the dashboard **Alerts** tab, **Open investigation** reuses the latest
saved report for that alert. **Regenerate investigation** creates a fresh
report and may invoke the configured LLM, potentially incurring charges. The
report page displays persisted Markdown, provides a download, and shows the
recorded steps.

``POST /investigations`` accepts an ``anomaly_id`` (optionally with
``branch_id``), or ``branch_id`` plus ``period_start`` and ``period_end``;
``aspect`` is optional. For an alert, ``refresh: true`` bypasses the saved
report and creates a new investigation; the previous report remains available.
The request is synchronous and returns an investigation ID when complete. Use
``GET /investigations/{investigation_id}`` to fetch the report. The API has no
authentication; keep it on trusted local infrastructure.