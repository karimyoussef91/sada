Getting Started
===============

Prerequisites
-------------

Install Docker Desktop (or Docker Engine with the Compose plugin) and ensure the
Docker daemon is running. The browser-facing services publish the API on port
``8000`` and Streamlit on port ``8501``.

Start the browser demo
----------------------

From the repository root, copy the example environment file if you do not
already have a local ``.env``. Provider keys are optional for the basic demo.

.. code-block:: bash

   cp .env.example .env
   docker compose -f infra/docker-compose.yml up --build -d

Apply database migrations and load the fictional sample reviews:

.. code-block:: bash

   docker compose -f infra/docker-compose.yml exec api alembic -c core/alembic.ini upgrade head
   docker compose -f infra/docker-compose.yml exec api python -m data.seed.load

Open the browser UI at http://localhost:8501. The API health check is at
http://localhost:8000/health and its interactive OpenAPI page is at
http://localhost:8000/docs.

The equivalent ``make demo`` target builds and starts the stack, applies
migrations, and loads the seed data. To shut down services without deleting
their persistent volumes:

.. code-block:: bash

   docker compose -f infra/docker-compose.yml down

Environment setup
-----------------

The example ``.env`` configures Postgres and Redis for Compose service names
``db`` and ``redis``. Keep the real ``.env`` out of version control. To enable
paid integrations, add provider credentials and review the privacy and cost
notes in :doc:`privacy-security` before sending real review data.