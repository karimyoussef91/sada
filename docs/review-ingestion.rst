Review Ingestion
================

CSV and Excel imports
---------------------

``POST /imports/reviews`` accepts a multipart ``file`` (UTF-8 CSV or XLSX), an
existing ``branch_id``, and a lowercase ``source`` identifier such as
``talabat`` or ``csv``. A fictional example is available at
``data/examples/reviews.csv``.

Required columns are ``text`` and ``created_at``. Optional columns are
``rating``, ``external_id``, and ``author``. Dates must be ISO 8601 or Excel
date cells; timezone-naive dates are interpreted as UTC. Ratings, if present,
must be whole numbers from 1 through 5. For different input headers, provide a
JSON ``column_mapping`` form field, for example
``{"text":"review","created_at":"date"}``. Excel uses the first sheet
unless a sheet name is supplied in ``sheet``.

Limits are 5 MB per file, 10,000 rows, 100 columns, and 10,000 characters per
cell. Spreadsheet formulas are rejected. Invalid files are rejected before
insertion. The response reports inserted, duplicate, rejected, and queued row
counts.

.. code-block:: bash

   curl -X POST http://localhost:8000/imports/reviews \
     -F 'file=@data/examples/reviews.csv' -F 'branch_id=1' -F 'source=csv'

If an ``author`` column has values, configure ``REVIEWER_HASH_KEY`` with a
private, stable random value of at least 32 bytes before importing. Author names
are replaced with HMAC-SHA-256; raw names and other unmapped columns are not
stored. See :doc:`privacy-security` for pseudonymization, retention, and access
control limitations.

Google Maps collection
----------------------

The MVP connector uses SerpApi's Google Maps Reviews API, a paid third-party
service rather than Google's official Places API. It collects newest-first
reviews for one Place ID, up to five pages and 60 reviews per page. Each page
is a provider request, so collection can consume quota; this is a bounded
snapshot, not a complete historical export. Google's public Places API returns
at most five reviews per place. The full official Google Business Profile
Reviews API requires OAuth access to a business the customer owns or manages.

Set ``SERPAPI_API_KEY`` in ``.env`` and restart the API. Keep the key
server-side. Check SerpApi pricing and the current plan before testing. In
**Businesses and branches**, create a business and branch, mark competitor
status if applicable, then choose the branch in the Google Maps collection
form. On first collection, Sada searches with the business name and city, then
caches the resolved Place ID. The branch name is not sent to search. Confirm
the returned place name and address; if the match is wrong, set an explicit
mapping with ``PUT /branches/{branch_id}/google-maps/place-id``.

The initial name lookup is one extra request in addition to the selected review
pages. Collection deduplicates results and queues valid new reviews. Place
search logs may include the query and candidate place names/addresses, but not
the API key or review text. Reviewer names are not stored.

One-page smoke test
-------------------

1. Add ``SERPAPI_API_KEY`` to ``.env`` and start the stack with ``make up``.
2. Ensure at least one branch exists. Open http://localhost:8501 and choose
   **Businesses and branches**.
3. Create a business and branch matching the listing, select it, set **Review
   pages** to ``1``, and submit.
4. Confirm ``place_name`` and ``place_address``, then inspect inserted,
   duplicate, rejected, and queued counts.
5. Repeat the request; the cached Place ID is reused and existing reviews
   should be deduplicated.

The equivalent API call is:

.. code-block:: bash

   curl -X POST http://localhost:8000/branches/1/google-maps/reviews/collect \
     -H 'Content-Type: application/json' \
     -d '{"max_pages":1,"language":"ar"}'

Collection sends the Place ID to SerpApi. Review text may subsequently be sent
to the configured analysis provider; review :doc:`privacy-security` before
using real data.