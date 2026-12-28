Demo Data
=========

The seed dataset contains about 3,000 fictional reviews for an invented
restaurant chain. It is reproducible and contains no real reviews or people.
Generate the JSONL fixture with:

.. code-block:: bash

   python -m data.seed.generate

Load the generated reviews after the database migrations:

.. code-block:: bash

   docker compose -f infra/docker-compose.yml exec api python -m data.seed.load

The loader is safe to rerun: existing sample rows are not duplicated. To
replace the synthetic reviews after regenerating the fixture:

.. code-block:: bash

   docker compose -f infra/docker-compose.yml exec api python -m data.seed.load --reset

Planted scenarios
-----------------

The seed spans 24 weeks beginning Monday, 2026-06-15. It contains three
scenarios designed to exercise analysis and reporting:

* Maadi delivery complaints increase from week 18 (2026-10-12), concentrated
  on Talabat.
* Burger El-Hara Olaya gradually declines in taste sentiment beginning week 8
  (2026-08-03).
* Zamalek has noisy weekly outcomes without a clear trend. Smash Alley in Olaya
  is a competitor control.

The generator stores fixture labels in ``raw_payload.seed_labels`` for
evaluation and deterministic sample selection. Those labels are not model
analysis results and must not be used by production analysis/report logic.

To analyze a report-oriented sample, see :doc:`sentiment-analysis`.