# kg-forge runner. `make help` lists targets. Recipe tabs are required.

.PHONY: help check test lint format

help: ## List targets
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  %-8s %s\n", $$1, $$2}'

check: ## Everything that must pass: ruff, then tests
	uv run ruff check .
	uv run ruff format --check .
	uv run pytest

test: ## Run every test (contract and runner)
	uv run pytest

lint: ## ruff check, then ruff format --check
	uv run ruff check .
	uv run ruff format --check .

format: ## Apply ruff format and safe fixes
	uv run ruff format .
	uv run ruff check --fix .
