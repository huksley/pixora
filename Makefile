.PHONY: deps test run dev clean

PORT ?= 8000

deps:
	uv sync

test:
	uv run pytest -q

run:
	PORT=$(PORT) uv run main.py

dev:
	uv run uvicorn main:app --reload --port $(PORT)

clean:
	rm -rf .venv .pytest_cache __pycache__
