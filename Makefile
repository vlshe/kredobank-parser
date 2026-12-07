.PHONY: sync lint format typecheck test build check

sync:
	uv sync

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run mypy src tests

test:
	uv run pytest -v

build:
	rm -rf dist
	uv build

check: lint typecheck test
