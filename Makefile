COMPOSE := docker compose -f infra/docker-compose.yml

.PHONY: up down build logs ps shell migrate test lint fmt lock clean

.env:
	cp .env.example .env

up: .env
	$(COMPOSE) up -d --build
	@echo "API docs: http://localhost:8000/docs   UI: http://localhost:8501"

down:
	$(COMPOSE) down

build: .env
	$(COMPOSE) build

logs:
	$(COMPOSE) logs -f --tail=100

ps:
	$(COMPOSE) ps

shell:
	$(COMPOSE) exec api bash

migrate:
	$(COMPOSE) exec api alembic -c core/alembic.ini upgrade head

test:
	$(COMPOSE) exec api pytest -q

lint:
	$(COMPOSE) exec api ruff check .
	$(COMPOSE) exec api ruff format --check .

fmt:
	$(COMPOSE) exec api ruff check --fix .
	$(COMPOSE) exec api ruff format .

lock:
	docker run --rm -v "$$PWD":/w -w /w ghcr.io/astral-sh/uv:python3.12-bookworm-slim uv lock

clean:
	$(COMPOSE) down -v
