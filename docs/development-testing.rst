Development and Testing
=======================

Run the automated test suite from the repository root:

.. code-block:: bash

   pytest -q

Or run it inside the API container:

.. code-block:: bash

   docker compose -f infra/docker-compose.yml exec api pytest -q

Focused suites
--------------

.. code-block:: bash

   pytest -q tests/test_csv_import.py tests/test_google_maps.py tests/test_google_maps_api.py
   pytest -q tests/test_absa.py tests/test_absa_store.py tests/test_analysis_queue.py
   pytest -q tests/test_investigation_metrics.py tests/test_business_api.py
   pytest -q tests/test_investigation.py tests/test_investigation_schema.py tests/test_investigation_advanced.py
   pytest -q tests/test_seed_spec.py tests/test_seed_generator.py tests/test_seed_loader.py

The tests use mocked provider calls and database fixtures. They do not require
Anthropic, Gemini, or SerpApi credentials and do not consume provider quota.

Lint and formatting
-------------------

.. code-block:: bash

   docker compose -f infra/docker-compose.yml exec api ruff check .
   docker compose -f infra/docker-compose.yml exec api ruff format --check .

The project is configured for Python 3.12. To run provider-backed smoke tests,
use a small fictional sample and follow the specific procedures in
:doc:`sentiment-analysis` and :doc:`investigation-agent`.