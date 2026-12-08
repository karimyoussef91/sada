# Sada: local environment setup (Docker + VS Code Dev Containers)

A step-by-step guide to create the `sada` repo, run the whole stack in Docker, and develop inside the container from VS Code. Every file below is ready to paste. Week 1 of the MVP plan starts from here.

**Your machine:** MacBook Pro 15" (2018), Intel Core i7 6-core, 16 GB RAM, macOS Sequoia, Docker Desktop, VS Code.

**What you end up with**

```
make up  →  db (Postgres 16 + pgvector) · redis · api (FastAPI :8000) · worker · ui (Streamlit :8501)
```

One Python image runs the api, the worker and the UI, each with its own command. Postgres and Redis use official images. You write code inside the `api` container, so the editor, the tests and the running app all use the same Python and the same packages.

---

## Step 0: Prepare the Mac (once)

**Docker Desktop settings**

- *Settings → Resources → Advanced:* **CPUs 4**, **Memory 8 GB**, Swap 1 GB, disk limit 64 GB or more. The whole stack needs only about 2 to 3 GB, so this leaves room for the embedding model and for macOS.
- *Settings → General:* file sharing implementation **VirtioFS** (the fastest option on macOS). Leave "Use containerd for pulling and storing images" at its default.
- Click *Apply & restart*.

**VS Code extensions on the Mac** (the host side)

- **Dev Containers** (`ms-vscode-remote.remote-containers`)
- **Container Tools** (`ms-azuretools.vscode-containers`), Microsoft's Docker extension, to see containers and logs.

The Python, Pylance, Ruff and TOML extensions are installed *inside* the container automatically (step 7), so you don't need them on the Mac.

**Command-line tools:** you need only `git` and `make`, which come with the Xcode Command Line Tools (`xcode-select --install`). You do **not** need Python or uv on the Mac: they live in the container.

**What this laptop changes in the plan**

| Topic | Decision |
|---|---|
| Architecture | Intel (x86_64): every image runs natively, with no ARM emulation problems. |
| LLM | No usable GPU, so the LLM runs through an API (Claude or GPT), as the plan already says. |
| Embeddings | `intfloat/multilingual-e5-small` on CPU is fine for 3,000 reviews. `bge-m3` works but is slow and needs about 2 to 3 GB of RAM: run it once if you want it, and cache the vectors in pgvector. |
| MARBERT baseline | Skip it locally, or run it in Google Colab. It's already early on the cut list. |
| File syncing | Slow on macOS. Bind-mount only the source folders, keep the virtualenv inside the container (`/opt/venv`), and use named volumes for Postgres and Redis. The files below already do all three. |

---

## Step 1: Create the repo on GitHub and clone it

1. On GitHub: **New repository** → name `sada` → **Private** (make it public when it's ready for Mostaql) → *Add .gitignore:* **Python** → *License:* **MIT** → *Create*.
2. Clone it and open it:

```bash
cd ~/code            # or wherever you keep projects
git clone git@github.com:<your-username>/sada.git
cd sada
code .
```

The GitHub Python `.gitignore` already ignores `.env`, `.venv/`, `__pycache__/`, `.pytest_cache/` and `.ruff_cache/`. Don't remove those lines.

---

## Step 2: Scaffold the folders

This follows section 7 of the MVP plan, plus one small addition: **`core/`**, which holds the settings and the database and Redis clients that the api, the workers and the agent all share.

```bash
mkdir -p api workers connectors analysis/prompts agent/prompts detection ui/pages \
         data/seed evals infra/db tests docs core .devcontainer .github/workflows

for d in api core workers connectors analysis agent detection ui data data/seed evals tests; do
  touch "$d/__init__.py"
done
touch docs/.gitkeep ui/pages/.gitkeep analysis/prompts/.gitkeep agent/prompts/.gitkeep
```

Final layout:

```
sada/
├── .devcontainer/      # devcontainer.json, docker-compose.devcontainer.yml
├── .github/workflows/  # ci.yml
├── agent/              # graph.py, tools.py, prompts/, report.py
├── analysis/           # absa.py, prompts/, embeddings.py, dialect.py
├── api/                # main.py (FastAPI), routers, schemas
├── connectors/         # base.py, google_maps.py, talabat.py, csv_import.py
├── core/               # settings.py, clients.py   ← shared config and clients
├── data/seed/          # generate.py, ground_truth.yaml
├── detection/          # anomaly.py
├── docs/               # architecture.png, demo.gif
├── evals/              # absa_eval.py, agent_eval.py, labeled_200.jsonl
├── infra/              # Dockerfile, docker-compose.yml, db/init.sql
├── tests/
├── ui/                 # streamlit_app.py, pages/
├── workers/            # main.py, later ingest_worker.py, analyze_worker.py, metrics_job.py
├── .dockerignore
├── .env.example
├── Makefile
├── pyproject.toml
├── uv.lock
└── README.md
```

Add `.dockerignore` at the root, so the build context stays small and your `.env` never goes into the image:

```gitignore
.git
.venv
.env
**/__pycache__
.pytest_cache
.ruff_cache
docs/*.gif
```

---

## Step 3: Dependencies with uv (`pyproject.toml`)

`uv` is fast and gives you a lockfile (`uv.lock`) that pins every package. The same lockfile is used by Docker and by CI, so all three always agree.

`pyproject.toml`:

```toml
[project]
name = "sada"
version = "0.1.0"
description = "Multi-source Arabic customer review analyzer with an investigation agent"
readme = "README.md"
requires-python = ">=3.12,<3.13"
dependencies = [
    "fastapi>=0.115",
    "uvicorn[standard]>=0.30",
    "pydantic-settings>=2.4",
    "sqlalchemy>=2.0",
    "psycopg[binary]>=3.2",
    "pgvector>=0.3",
    "alembic>=1.13",
    "redis>=5.0",
    "httpx>=0.27",
    "langgraph>=0.2",
    "streamlit>=1.38",
    "plotly>=5.24",
]

[dependency-groups]
dev = [
    "pytest>=8.3",
    "ruff>=0.6",
]

[tool.uv]
# The repo is an application, not a library: install dependencies only.
package = false

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "I", "UP", "B"]

[tool.pytest.ini_options]
pythonpath = ["."]
testpaths = ["tests"]
```

Notes:

- `package = false` tells uv this is an app, not a library: it installs the dependencies, and your code runs from `/app` through `PYTHONPATH`.
- Python is pinned to 3.12 to match the Docker image.
- The LLM SDK (`anthropic` or `openai`) and the embedding packages are left out on purpose. Add them when you start Week 2 (see "Adding dependencies later" at the end).

**Generate the lockfile without installing anything on the Mac:**

```bash
docker run --rm -v "$PWD":/w -w /w ghcr.io/astral-sh/uv:python3.12-bookworm-slim uv lock
```

After step 8 this is simply `make lock`. Commit `uv.lock`.

---

## Step 4: `infra/Dockerfile`

```dockerfile
# One image for api, worker and ui. Each service picks its own command.
FROM python:3.12-slim

# uv binary (pin a version, e.g. :0.11, once you're happy with it)
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

RUN apt-get update \
    && apt-get install -y --no-install-recommends git curl \
    && rm -rf /var/lib/apt/lists/*

# Non-root user. UID 1000 keeps file ownership sane on bind mounts.
RUN useradd --create-home --uid 1000 --shell /bin/bash app \
    && mkdir -p /app /opt/venv \
    && chown -R app:app /app /opt/venv

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1

USER app
WORKDIR /app

# Dependencies first (cached layer): only re-runs when the lockfile changes.
COPY --chown=app:app pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/home/app/.cache/uv,uid=1000,gid=1000 \
    uv sync --frozen

# Then the code. In local dev, compose bind-mounts the source folders over this.
COPY --chown=app:app . .

EXPOSE 8000 8501
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

Why it looks like this:

- **The virtualenv lives in `/opt/venv`**, outside `/app`. When compose bind-mounts your code over `/app`, the installed packages are not hidden, and macOS never has to sync thousands of package files.
- **Dependencies are installed before the code is copied**, so editing code doesn't reinstall packages. Only a change to `uv.lock` does.
- **It runs as a non-root user** (`app`, UID 1000).
- `git` is included so you can commit from the VS Code terminal inside the container, and `curl` is there for the healthcheck.

---

## Step 5: `infra/docker-compose.yml`

```yaml
name: sada

x-app: &app
  build:
    context: ..
    dockerfile: infra/Dockerfile
  image: sada-app:dev
  env_file: ../.env
  # Bind-mount only the source folders (faster on macOS). The venv stays in /opt/venv.
  volumes:
    - ../api:/app/api
    - ../core:/app/core
    - ../workers:/app/workers
    - ../connectors:/app/connectors
    - ../analysis:/app/analysis
    - ../agent:/app/agent
    - ../detection:/app/detection
    - ../ui:/app/ui
    - ../data:/app/data
    - ../evals:/app/evals
    - ../tests:/app/tests
  depends_on:
    db:
      condition: service_healthy
    redis:
      condition: service_healthy

services:
  db:
    image: pgvector/pgvector:pg16
    env_file: ../.env
    ports:
      - "5433:5432"   # 5433 on the Mac, to avoid clashing with a local Postgres
    volumes:
      - pgdata:/var/lib/postgresql/data
      - ./db/init.sql:/docker-entrypoint-initdb.d/01-init.sql:ro
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $${POSTGRES_USER} -d $${POSTGRES_DB}"]
      interval: 5s
      timeout: 3s
      retries: 10

  redis:
    image: redis:7-alpine
    command: ["redis-server", "--appendonly", "yes"]
    ports:
      - "6379:6379"
    volumes:
      - redisdata:/data
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
      timeout: 3s
      retries: 10

  api:
    <<: *app
    command: ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
    ports:
      - "8000:8000"
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://localhost:8000/health"]
      interval: 10s
      timeout: 3s
      retries: 6
      start_period: 10s

  worker:
    <<: *app
    command: ["python", "-m", "workers.main"]

  ui:
    <<: *app
    command: ["streamlit", "run", "ui/streamlit_app.py",
              "--server.address=0.0.0.0", "--server.port=8501", "--server.runOnSave=true"]
    environment:
      API_URL: http://api:8000
    ports:
      - "8501:8501"
    depends_on:
      api:
        condition: service_healthy

volumes:
  pgdata:
  redisdata:
```

And the Postgres init script, `infra/db/init.sql`, which turns on pgvector the first time the database volume is created:

```sql
-- Runs once, the first time the Postgres volume is created.
CREATE EXTENSION IF NOT EXISTS vector;
```

What this gives you:

- **Healthchecks:** the api, the worker and the UI start only when Postgres and Redis are healthy, and the UI waits until the api is healthy.
- **Named volumes** (`pgdata`, `redisdata`): the data survives `make down` and is fast on macOS. Only `make clean` deletes it.
- **Live reload:** uvicorn uses `--reload` and Streamlit uses `runOnSave`, so you save a file and the change is live.
- **Ports on the Mac:** api on `8000`, UI on `8501`, Redis on `6379`, and Postgres on **`5433`** (not 5432), so it never clashes with a Postgres installed on the Mac. A GUI client such as TablePlus or DBeaver connects to `localhost:5433` with user, password and database `sada`.

---

## Step 6: `.env.example`

Commit this file. The real `.env` stays out of git (the Python `.gitignore` already ignores it).

```bash
# Copy to .env (make up does it for you). Never commit .env.

# --- Postgres (read by the db container) ---
POSTGRES_USER=sada
POSTGRES_PASSWORD=sada
POSTGRES_DB=sada

# --- App (inside Docker the hosts are the service names: db, redis) ---
DATABASE_URL=postgresql+psycopg://sada:sada@db:5432/sada
REDIS_URL=redis://redis:6379/0

# --- LLM (no usable GPU on this laptop, so the LLM runs through an API) ---
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=
OPENAI_API_KEY=

# --- Embeddings (CPU) ---
EMBEDDING_MODEL=intfloat/multilingual-e5-small

# --- macOS: uncomment if uvicorn --reload doesn't notice file changes ---
# WATCHFILES_FORCE_POLLING=true
```

Create your own copy and add your API key:

```bash
cp .env.example .env     # make up also does this if .env is missing
```

Inside Docker, the hosts are the service names (`db`, `redis`). From the Mac they are `localhost:5433` and `localhost:6379`.

---

## Step 7: Dev Container (`.devcontainer/`)

`.devcontainer/devcontainer.json`:

```json
{
  "name": "sada",
  "dockerComposeFile": ["../infra/docker-compose.yml", "docker-compose.devcontainer.yml"],
  "service": "api",
  "runServices": ["db", "redis", "api"],
  "workspaceFolder": "/app",
  "remoteUser": "app",
  "shutdownAction": "stopCompose",
  "forwardPorts": [8000, 8501, 5433],
  "customizations": {
    "vscode": {
      "extensions": [
        "ms-python.python",
        "ms-python.vscode-pylance",
        "charliermarsh.ruff",
        "tamasfe.even-better-toml"
      ],
      "settings": {
        "python.defaultInterpreterPath": "/opt/venv/bin/python",
        "python.testing.pytestEnabled": true,
        "python.testing.pytestArgs": ["tests"],
        "[python]": {
          "editor.defaultFormatter": "charliermarsh.ruff",
          "editor.formatOnSave": true,
          "editor.codeActionsOnSave": { "source.organizeImports": "explicit" }
        }
      }
    }
  }
}
```

`.devcontainer/docker-compose.devcontainer.yml`, which mounts the whole repo into the `api` container only while you're developing:

```yaml
# Layered on top of infra/docker-compose.yml when VS Code opens the dev container.
# Relative paths resolve from infra/ (the first compose file's folder), so .. is the repo root.
services:
  api:
    volumes:
      - ..:/app:cached   # the whole repo, so you can also edit README, pyproject, CI, etc.
```

**Using it:** in VS Code, open the command palette (⇧⌘P) → **Dev Containers: Reopen in Container**. The first build takes a few minutes. After that:

- The VS Code terminal is a shell inside the `api` container. `python`, `pytest`, `ruff` and `uv` are all there.
- The Python interpreter is `/opt/venv/bin/python`, so imports, autocomplete and the test explorer just work.
- Save a file and uvicorn reloads.
- **Reopen Folder Locally** returns you to the Mac. `shutdownAction: stopCompose` stops the containers when you close the window.

Dev Containers starts only `db`, `redis` and `api`. When you need the worker and the UI too, run `make up` from a Mac terminal (or ask the container to start them with Container Tools).

---

## Step 8: `Makefile`

Run these from a **Mac terminal**, in the repo root. Indentation in a Makefile **must be tabs**, not spaces: if you paste and see `missing separator`, that's the cause.

```makefile
COMPOSE := docker compose -f infra/docker-compose.yml

.PHONY: up down build logs ps shell test lint fmt lock clean

.env:
	cp .env.example .env

up: .env ## Build if needed and start everything
	$(COMPOSE) up -d --build
	@echo "API docs: http://localhost:8000/docs   UI: http://localhost:8501"

down: ## Stop containers (data volumes are kept)
	$(COMPOSE) down

build: .env ## Rebuild the image (after adding dependencies)
	$(COMPOSE) build

logs: ## Follow the logs of all services
	$(COMPOSE) logs -f --tail=100

ps:
	$(COMPOSE) ps

shell: ## Bash inside the api container
	$(COMPOSE) exec api bash

test: ## Run pytest inside the api container
	$(COMPOSE) exec api pytest -q

lint:
	$(COMPOSE) exec api ruff check .
	$(COMPOSE) exec api ruff format --check .

fmt:
	$(COMPOSE) exec api ruff check --fix .
	$(COMPOSE) exec api ruff format .

lock: ## Regenerate uv.lock without installing uv on the Mac
	docker run --rm -v "$$PWD":/w -w /w ghcr.io/astral-sh/uv:python3.12-bookworm-slim uv lock

clean: ## Stop and DELETE the database and Redis volumes
	$(COMPOSE) down -v
```

Later, in Week 1, add `make demo`, which runs the migrations and `python -m data.seed.generate` inside the `api` container to load the 3,000 seed reviews:

```makefile
demo: up
	$(COMPOSE) exec api alembic upgrade head
	$(COMPOSE) exec api python -m data.seed.generate
```

---

## Step 9: Smoke test (`/health` and one pytest)

`core/settings.py`:

```python
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://sada:sada@localhost:5433/sada"
    redis_url: str = "redis://localhost:6379/0"
    llm_provider: str = "anthropic"
    anthropic_api_key: str = ""
    openai_api_key: str = ""


settings = Settings()
```

`core/clients.py`:

```python
from functools import lru_cache

import redis
from sqlalchemy import Engine, create_engine

from core.settings import settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(settings.database_url, pool_pre_ping=True)


@lru_cache
def get_redis() -> redis.Redis:
    return redis.Redis.from_url(settings.redis_url, socket_connect_timeout=2)
```

`api/main.py`:

```python
from fastapi import FastAPI, Response, status
from sqlalchemy import text

from core.clients import get_engine, get_redis

app = FastAPI(title="Sada API", version="0.1.0")


@app.get("/health")
def health(response: Response) -> dict:
    checks: dict[str, str] = {}

    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
            has_vector = conn.execute(
                text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
            ).scalar()
        checks["db"] = "ok" if has_vector else "ok (pgvector missing)"
    except Exception as exc:
        checks["db"] = f"error: {exc.__class__.__name__}"

    try:
        get_redis().ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = f"error: {exc.__class__.__name__}"

    healthy = all(v.startswith("ok") for v in checks.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ok" if healthy else "degraded", **checks}
```

`workers/main.py` (a placeholder until Week 2 replaces it with Redis Streams consumers):

```python
"""Placeholder worker. Week 2 replaces this with Redis Streams consumers."""

import logging
import time

from core.clients import get_redis

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("worker")


def main() -> None:
    r = get_redis()
    while True:
        try:
            r.ping()
            log.info("worker alive, redis ok")
        except Exception as exc:
            log.warning("redis not reachable: %s", exc)
        time.sleep(30)


if __name__ == "__main__":
    main()
```

`ui/streamlit_app.py`:

```python
import os

import httpx
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")

st.set_page_config(page_title="Sada", layout="wide")
st.title("Sada: Arabic review analyzer")

try:
    health = httpx.get(f"{API_URL}/health", timeout=3).json()
    st.success(f"API status: {health['status']}")
    st.json(health)
except Exception as exc:
    st.error(f"API not reachable at {API_URL}: {exc}")
```

`tests/test_health.py`:

```python
from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


def test_health_reports_db_and_redis():
    resp = client.get("/health")
    body = resp.json()
    assert resp.status_code == 200, body
    assert body["status"] == "ok"
    assert body["db"] == "ok"
    assert body["redis"] == "ok"
```

**Run it**

```bash
make lock      # only if you haven't generated uv.lock yet
make up        # first build: a few minutes
make ps        # every service should be "running", db/redis/api "healthy"
```

Then check:

1. <http://localhost:8000/health> returns `{"status":"ok","db":"ok","redis":"ok"}`.
2. <http://localhost:8000/docs> shows the Swagger UI.
3. <http://localhost:8501> shows the Streamlit page with a green "API status: ok".
4. `make test` → `1 passed`. `make lint` → no errors.
5. `make logs` shows `worker alive, redis ok` every 30 seconds.

Commit:

```bash
git add .
git commit -m "Scaffold: Docker Compose stack, dev container, health check, CI"
git push
```

**If something fails**

| Symptom | Fix |
|---|---|
| `uv.lock not found` during build | Run `make lock`, then `make up`. |
| `port is already allocated` | Something on the Mac uses 8000, 8501, 6379 or 5433. Stop it, or change the left-hand port in the compose file. |
| `/health` says `pgvector missing` | The volume was created before `init.sql` existed. Run `make clean && make up` (this deletes local DB data). |
| Saving a file doesn't reload the api | Uncomment `WATCHFILES_FORCE_POLLING=true` in `.env`, then `make down && make up`. |
| Slow everything | Check that Docker Desktop has 4 CPUs / 8 GB and VirtioFS (step 0). |
| `missing separator` from make | The Makefile has spaces where it needs tabs. |

---

## Step 10: CI with GitHub Actions

`.github/workflows/ci.yml` runs ruff and pytest on every push and pull request. It starts real Postgres (with pgvector) and Redis as service containers, so the same health test runs in CI:

```yaml
name: CI

on:
  push:
  pull_request:

jobs:
  test:
    runs-on: ubuntu-latest

    services:
      db:
        image: pgvector/pgvector:pg16
        env:
          POSTGRES_USER: sada
          POSTGRES_PASSWORD: sada
          POSTGRES_DB: sada
        ports: ["5432:5432"]
        options: >-
          --health-cmd "pg_isready -U sada -d sada"
          --health-interval 5s --health-timeout 3s --health-retries 10
      redis:
        image: redis:7-alpine
        ports: ["6379:6379"]
        options: >-
          --health-cmd "redis-cli ping"
          --health-interval 5s --health-timeout 3s --health-retries 10

    env:
      DATABASE_URL: postgresql+psycopg://sada:sada@localhost:5432/sada
      REDIS_URL: redis://localhost:6379/0

    steps:
      - uses: actions/checkout@v5
      - uses: astral-sh/setup-uv@v6
        with:
          enable-cache: true
      - run: uv python install 3.12
      - run: uv sync --frozen
      - name: Enable pgvector
        run: PGPASSWORD=sada psql -h localhost -U sada -d sada -f infra/db/init.sql
      - run: uv run ruff check .
      - run: uv run ruff format --check .
      - run: uv run pytest -q
```

After you push, open the repo's **Actions** tab to see it run. When it's green, add the badge to the top of `README.md`:

```markdown
![CI](https://github.com/<your-username>/sada/actions/workflows/ci.yml/badge.svg)
```

---

## Adding dependencies later

Inside the dev container terminal:

```bash
uv add anthropic            # updates pyproject.toml, uv.lock and /opt/venv
```

Then, from the Mac, run `make build && make up` so the worker and UI containers get the new package too. Commit `pyproject.toml` and `uv.lock` together.

**Week 2, embeddings on CPU.** `sentence-transformers` pulls in PyTorch, and the default Linux build of PyTorch ships CUDA libraries (several GB) that this laptop can't use. Point uv at the CPU-only build first by adding this to `pyproject.toml`:

```toml
[[tool.uv.index]]
name = "pytorch-cpu"
url = "https://download.pytorch.org/whl/cpu"
explicit = true

[tool.uv.sources]
torch = [{ index = "pytorch-cpu" }]
```

Then `uv add sentence-transformers torch`. Load `intfloat/multilingual-e5-small` once per worker process, embed in batches, and store the vectors in pgvector so nothing is recomputed. To keep downloaded models across rebuilds, add a named volume for `/home/app/.cache/huggingface` to the `x-app` block.

---

## Checklist

- [ ] Docker Desktop: 4 CPUs, 8 GB, VirtioFS
- [ ] Repo created (private, Python .gitignore, MIT) and cloned
- [ ] Folders scaffolded, `.dockerignore` added
- [ ] `pyproject.toml` + `uv.lock` committed
- [ ] `infra/Dockerfile`, `infra/docker-compose.yml`, `infra/db/init.sql`
- [ ] `.env.example` committed, `.env` created locally with your API key
- [ ] Dev container opens, interpreter is `/opt/venv/bin/python`
- [ ] `make up` → `/health` ok, `/docs` and the UI load
- [ ] `make test` and `make lint` pass
- [ ] CI green on GitHub

Next in Week 1: the database schema and Alembic migrations, then the seed data generator and `make demo`.
