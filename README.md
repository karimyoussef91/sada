# Sada

[![CI](https://github.com/karimyoussef91/sada/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/karimyoussef91/sada/actions/workflows/ci.yml)

<p align="center">
   <img src="assets/logos/sada-logo.svg" alt="Sada" width="320">
</p>

Sada analyzes Arabic customer reviews from multiple sources, turning review text into sentiment, weekly metrics, and alerts.
Its Investigation Agent uses review and metric evidence to produce bounded reports and abstains when the evidence is insufficient.

## Run the browser demo

You need Docker Desktop or Docker Engine with the Compose plugin. From the repository root:

1. Create `.env` from the example only if you do not already have one:

   ```bash
   test -f .env || cp .env.example .env
   ```

2. Build the application image:

   ```bash
   docker compose -f infra/docker-compose.yml build
   ```

3. Start the services:

   ```bash
   docker compose -f infra/docker-compose.yml up -d
   ```

4. Apply migrations and load fictional demo reviews:

   ```bash
   docker compose -f infra/docker-compose.yml exec api alembic -c core/alembic.ini upgrade head
   docker compose -f infra/docker-compose.yml exec api python -m data.seed.load
   ```

5. Open **http://localhost:8501** in your browser. The API health check is at
   http://localhost:8000/health.

For a fresh startup with the UI, API, database, and Redis but without the
analysis or metrics workers, use this instead of step 3:

```bash
docker compose -f infra/docker-compose.yml up -d db redis api ui
```

Pending analysis jobs will wait until the analysis worker is started. Weekly
metrics and alerts will not refresh until the metrics worker is started.
If the workers are already running, stop them explicitly:

```bash
docker compose -f infra/docker-compose.yml stop worker metrics-worker
```

## Stop and remove containers

From the repository root, the default command stops and removes the project's
containers and Compose network but **keeps the database and Redis volumes**:

```bash
docker compose -f infra/docker-compose.yml down
```

The equivalent Make target is `make down`. Compose `down` accepts optional
service names and these options:

| Option | Effect | Removes this project's data volumes? |
| --- | --- | --- |
| `[SERVICE ...]` | Limit teardown to named services, when supported by the installed Compose version. | No, not by itself. |
| `--remove-orphans` | Also remove containers for services no longer in the Compose file. | No. |
| `--rmi local` | Remove service images without custom tags. | No. |
| `--rmi all` | Remove images used by the services. | No. |
| `-t`, `--timeout SECONDS` | Set the graceful shutdown timeout before killing containers. | No. |
| `-v`, `--volumes` | Remove Compose-declared named volumes and attached anonymous volumes. | **Yes.** |

This project stores PostgreSQL data in the named `pgdata` volume and Redis data
in `redisdata`. Removing them deletes reviews, analyses, metrics, alerts,
investigations, and Redis state. External volumes are not removed by Compose.
Removing images or orphan containers does not delete these volumes unless
`--volumes` is also supplied.

The Make target `make clean` has no options; it runs
`docker compose -f infra/docker-compose.yml down -v` and therefore **deletes
both `pgdata` and `redisdata`**. Use `make down` instead when you want to stop
the stack while preserving data.

## Demo for a Test Brand

<video controls width="100%">
   <source src="https://raw.githubusercontent.com/karimyoussef91/sada/main/assets/demos/video_demo_test_brand.mov" type="video/quicktime">
   Your browser does not support inline video.
</video>

[Open or download the test-brand demo video](assets/demos/video_demo_test_brand.mov).

## Documentation

The full Sphinx documentation is in [`docs/`](docs/index.rst) and is configured for
Read the Docs. It covers setup, architecture, development, demo data, review ingestion,
sentiment analysis, metrics and alerts, investigations, and privacy/security.

Build the HTML site (install its documentation dependencies first if needed):

```bash
python -m pip install -r docs/requirements.txt
python -m sphinx -b html docs docs/_build/html
```

Open `docs/_build/html/index.html` in a browser. For a remote workspace, serve
the built site and open the forwarded port:

```bash
python -m http.server 8001 --bind 0.0.0.0 --directory docs/_build/html
```

Then visit http://localhost:8001.
