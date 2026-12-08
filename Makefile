.PHONY: install test lint run

install:
	python -m pip install -e ".[test,dev]"

test:
	pytest

lint:
	ruff check .
	ruff format --check .

run:
	uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
