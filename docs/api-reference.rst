API Reference
=============

The running API provides interactive OpenAPI documentation at
http://localhost:8000/docs and a machine-readable schema at
http://localhost:8000/openapi.json.

Common endpoints
----------------

* ``GET /health`` checks API, database, and Redis health.
* ``GET /brands`` and ``GET /branches`` list businesses and branches.
* ``POST /imports/reviews`` imports CSV/XLSX review files.
* ``POST /branches/{branch_id}/google-maps/reviews/collect`` collects a bounded
  Google Maps review snapshot through SerpApi.
* ``GET /dashboard/branches`` provides dashboard summary data. Optional
  ``start_date`` and ``end_date`` must be supplied together.
* ``GET /branches/{branch_id}/metrics`` and
  ``GET /branches/{branch_id}/alerts`` return metrics and alerts.
* ``POST /investigations`` starts or refreshes an investigation;
  ``GET /investigations/{investigation_id}`` retrieves its persisted report.

For metrics filters, refresh behavior, input schemas, validation errors, and
response models, use the OpenAPI page for the running version. These endpoints
do not include authentication or business-level access controls; see
:doc:`privacy-security`.