SHELL := /bin/bash
PY ?= python3
VENV := .venv
BIN := $(VENV)/bin
PROFILE ?= offline
OFFLINE := VG_EMBEDDER=hashing VG_VERIFIER=lexical VG_INDEX_DIR=/tmp/verigraph-offline
ML := VG_EMBEDDER=sentence-transformers VG_VERIFIER=cross-encoder VG_INDEX_DIR=/tmp/verigraph-ml
CLOUD := VG_MODE=cloud VG_INDEX_DIR=/tmp/verigraph-cloud
ENVFOR = $(if $(filter ml,$(PROFILE)),$(ML),$(if $(filter cloud,$(PROFILE)),$(CLOUD),$(OFFLINE)))

.PHONY: help install install-ml dev api web test lint typecheck eval gate replays up run-local up-enterprise up-observability down deploy-free clean

help: ## list targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[1m%-18s\033[0m %s\n",$$1,$$2}'

install: ## backend (dev extras) + frontend deps
	$(PY) -m venv $(VENV) && $(BIN)/pip install -q -e "backend[dev]"
	cd frontend && npm ci

install-ml: install ## + CPU torch, sentence-transformers, DeBERTa NLI
	$(BIN)/pip install -q torch --index-url https://download.pytorch.org/whl/cpu
	$(BIN)/pip install -q -e "backend[ml,dev]"

api: ## run the API with hot reload (PROFILE=offline|ml|cloud)
	cd backend && $(ENVFOR) ../$(BIN)/verigraph serve --reload

web: ## run the frontend dev server
	cd frontend && npm run dev

dev: ## API + web together
	$(MAKE) -j2 api web

test: ## backend tests (offline, ~2 s)
	cd backend && ../$(BIN)/pytest -q

lint: ## ruff + eslint
	cd backend && ../$(BIN)/ruff check src tests && ../$(BIN)/ruff format --check src tests
	cd frontend && npm run lint

typecheck: ## mypy + tsc
	cd backend && ../$(BIN)/mypy
	cd frontend && npx tsc --noEmit

eval: ## golden-set ablation (PROFILE=offline|ml|cloud)
	cd backend && $(ENVFOR) VG_LOG_LEVEL=WARNING ../$(BIN)/verigraph eval

gate: ## eval + fail if VeriGraph is below the SLA in backend/evals/sla.json
	cd backend && $(ENVFOR) VG_LOG_LEVEL=WARNING ../$(BIN)/verigraph eval --gate

replays: ## re-record the frontend's replay runs and graph snapshot
	cd backend && $(OFFLINE) VG_LOG_LEVEL=WARNING ../$(BIN)/python scripts/record_replays.py ../frontend/src/data
	cp backend/evals/reports/latest.json frontend/src/data/eval-report.json

up: ## docker compose: API + web
	docker compose up --build

run-local: ## docker compose + Ollama: generative and fully local
	docker compose --profile local up -d ollama
	docker compose exec ollama ollama pull $${VG_OLLAMA_MODEL:-qwen3.8:27b}
	VG_MODE=local docker compose --profile local up --build

up-enterprise: ## docker compose + Neo4j + Qdrant
	VG_GRAPH_STORE=neo4j VG_VECTOR_STORE=qdrant docker compose --profile enterprise up --build

up-observability: ## docker compose + Arize Phoenix for OTel traces (http://localhost:6006)
	VG_OTEL_EXPORTER=otlp VG_OTEL_ENDPOINT=http://phoenix:6006/v1/traces docker compose --profile observability up --build

down: ## stop everything
	docker compose --profile local --profile enterprise --profile observability down

deploy-free: ## push the API to a Hugging Face Space (needs HF_TOKEN, HF_SPACE=user/space)
	./deploy/hf-space/push.sh

clean:
	rm -rf $(VENV) frontend/node_modules frontend/.next backend/data/index /tmp/verigraph-*
