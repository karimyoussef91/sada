Architecture and Capabilities
=============================

Sada is a local-first application composed of a FastAPI service, Streamlit UI,
PostgreSQL with pgvector, Redis Streams workers, and a bounded Investigation
Agent. Docker Compose runs the services; they share configuration and database
clients from ``core/``.

Core capabilities
-----------------

* **Review ingestion:** import CSV/XLSX files and collect newest-first Google
  Maps reviews using a configured Place ID. New valid reviews are deduplicated
  and queued transactionally for analysis.
* **Arabic sentiment analysis:** provider adapters return sentiment, dialect,
  sarcasm, aspect polarity, intensity, and exact evidence spans. The analysis
  worker consumes bounded batches from Redis Streams with retries and a
  dead-letter stream.
* **Branch metrics:** weekly Monday-to-Sunday UTC average ratings, review
  volumes, negative aspect ratios, and aspect-linked average ratings are
  persisted for API and dashboard queries.
* **Rating-drop alerts:** bounded rolling baselines identify significant drops;
  alert qualification is tracked separately from alert workflow status.
* **Investigation Agent:** quantify changes, retrieve exact review evidence,
  compare branches and sources, rank hypotheses, apply a critic gate, and
  persist an Arabic Markdown report with a compact step trace. It abstains when
  the evidence does not support a cause.
* **Browser interface:** the Streamlit dashboard presents branch ratings,
  complaint topics, trends, alerts, review operations, and persisted
  investigation reports.

Service map
-----------

``api`` serves REST endpoints on port 8000. ``ui`` serves Streamlit on port
8501. ``worker`` processes analysis jobs from Redis. ``metrics-worker``
refreshes weekly metrics and alerts. PostgreSQL and Redis data use named Docker
volumes and persist across container restarts.

The services do not provide authentication or business-level access controls;
see :doc:`privacy-security` before exposing them beyond a trusted local network.