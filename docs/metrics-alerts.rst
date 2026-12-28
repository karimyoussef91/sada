Weekly Metrics and Rating-Drop Alerts
=====================================

After migrations, ``metrics-worker`` processes branches immediately and then
hourly. It refreshes the latest 21 completed Monday-to-Sunday UTC weeks. Metrics
include branch-wide average rating and rated-review count, negative aspect
share and mention count, and average overall rating plus rated-review count for
reviews mentioning each aspect.

A review mentioning multiple aspects contributes to each aspect-linked metric.
Unrated reviews do not count toward rating averages or rated volumes. Only the
latest analysis per review is used; analyses without aspect results contribute
no aspect labels. Missing weeks have no corresponding metric. Recomputing a
week replaces its metrics, including deleting stale metrics with no data.
``avg_rating`` with a null aspect is branch-wide; ``avg_rating`` with an aspect
is the average overall review rating among reviews mentioning that aspect.

Alert detection
---------------

The detector evaluates a completed week against up to ten prior calendar
weeks, using an equally weighted mean and population standard deviation of
qualifying weekly average ratings. Defaults require at least five rated
reviews per qualifying week, three qualifying baseline weeks, a drop of at
least 0.3 stars, and a z-score no greater than -2. The z-score denominator has
a floor of 0.1 stars. These are initial heuristics, not validated statistical
guarantees.

Configure ``METRICS_MIN_WEEKLY_REVIEWS``, ``METRICS_MIN_BASELINE_WEEKS``,
``METRICS_MIN_RATING_DROP``, ``METRICS_Z_THRESHOLD``, and
``METRICS_INTERVAL_SECONDS`` in ``.env``. Alerts are persisted per branch,
metric, aspect, and week. ``qualification_state`` (``active``, ``cleared``, or
``insufficient_data``) is independent from workflow ``status`` (``open``,
``investigating``, ``resolved``, or ``dismissed``). Re-evaluation updates
measurements and qualification without changing workflow status or original
detection time. The worker does not send notifications or start investigations.

Routine processing and backfills
--------------------------------

Each hourly cycle refreshes 21 completed weeks and re-evaluates 11 target weeks
so late reviews and analyses can revise recent metrics and alerts. Older weeks
need explicit backfills. Backfills process each branch-week independently, so
completed weeks can be safely rerun after interruption.

Provide a Monday start and completed Sunday:

.. code-block:: bash

   docker compose -f infra/docker-compose.yml exec metrics-worker \
     python -m detection.run --once --from-week 2026-01-05 --through 2026-12-13

Omit ``--from-week`` to evaluate only the week containing ``--through``. Add
``--branch-id 12`` to limit a backfill to one branch. Dates must delimit
complete Monday-to-Sunday UTC weeks, and ``--through`` cannot be a future or
incomplete week. The first target week also refreshes up to ten prior weeks
needed for its baseline. The backfill exits nonzero if any branch fails; earlier
committed weeks remain safe to rerun.

Metrics and alerts API
----------------------

Read metrics with ``GET /branches/{branch_id}/metrics`` and alerts with
``GET /branches/{branch_id}/alerts``. Both accept ``limit`` (1-100) and
``offset``. Metrics also accepts ``metric`` (``avg_rating`` or
``negative_ratio``), ``aspect`` (for example ``delivery``), and inclusive
``start_date``/``end_date`` filters supplied together. A range includes every
Monday-to-Sunday UTC week it intersects and orders points chronologically. It
fills known metric/aspect series with ``value: null, volume: 0`` for missing
weeks; a measured zero is ``value: 0``. Without a range, metrics are sparse and
newest-first.

For example:

.. code-block:: text

   /branches/55/metrics?metric=negative_ratio&aspect=delivery&start_date=2026-10-01&end_date=2026-12-31