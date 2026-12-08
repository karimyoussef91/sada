# Environment setup steps

## Completed

1. Reviewed `env-setup.md` and checked the machine. Docker Desktop is available
   (Docker Engine 20.10.23, Linux `amd64`, 6 CPUs, about 8 GB RAM). The
   Dev Containers and Container Tools VS Code extensions are installed.
2. Created the documented project structure and starter files: Python package
   directories, API, worker, Streamlit UI, health test, Postgres initialization,
   Dockerfile, Compose configuration, Dev Container configuration, CI workflow,
   `README.md`, and `.dockerignore`.
3. Added `.gitignore` because this workspace did not have one. It excludes
   `.env`, Python bytecode, and the test/linter caches.
4. Created `.env` from `.env.example`. The API key values are blank; add your
   own credentials only if and when you configure an LLM provider.
5. Generated the workspace `uv.lock` using the guide's uv Docker
   image (no Python or uv installation on macOS required).
6. Validated both the base Compose config and the Dev Container Compose config.
7. Built and started the Dev Container services (`db`, `redis`, `api`) with:

   ```sh
   docker compose -f infra/docker-compose.yml \
     -f .devcontainer/docker-compose.devcontainer.yml up -d --build db redis api
   ```

8. Verified `http://localhost:8000/health` returned
   `{"status":"ok","db":"ok","redis":"ok"}`. Postgres, Redis, and API are healthy.
9. Ran `pytest -q` in the API container: **1 passed**. Ruff lint and format
   checks also passed.

## To finish on this Mac

- In VS Code, choose **Dev Containers: Reopen in Container**. The first
  container build is already complete.
- `make` currently fails because the active Xcode Command Line Tools path is
  missing `xcrun`:
  `/Library/Developer/CommandLineTools/usr/bin/xcrun`. The setup guide suggests
  installing/fixing the Command Line Tools with `xcode-select --install`.
  Until that is fixed, Compose commands can be run directly with `docker compose`.
- This directory was not a Git repository, so no GitHub repository was created,
  cloned, or pushed. Create/attach the intended remote before committing.
- The Dev Container starts only `db`, `redis`, and `api`. Start `worker` and
  `ui` later with `make up` (or an equivalent `docker compose up -d --build`)
  when you need the full application stack.
