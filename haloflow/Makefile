# HaloFlow — local development helpers.
# Run every target from the haloflow/ directory.

SHELL := /bin/bash
VENV  := .venv
PY    := python3.12

# alembic/env.py and tests/m01 read os.environ, and pydantic-settings does not
# export .env — so source it explicitly before those commands.
LOAD_ENV = set -a; [ -f .env ] && . ./.env; set +a;

# Lint/type/test scope currently mirrors .github/workflows/m01.yml (CP2-2a adds
# M02 and the shared tests/conftest.py; architecture v4 §6.1).
LINT_PATHS = src/haloflow/m01 src/haloflow/m02 src/haloflow/m05 src/haloflow/synthetic src/haloflow/composition.py src/haloflow/startup.py tests/conftest.py tests/m01 tests/m02 tests/m05 tests/synthetic tests/rf ci scripts/ci_test_report.py scripts/ci_compare_nodes.py alembic
TYPE_PATHS = src/haloflow/m01 src/haloflow/m02 src/haloflow/m05 src/haloflow/synthetic src/haloflow/composition.py src/haloflow/startup.py ci scripts/ci_test_report.py scripts/ci_compare_nodes.py tests/rf
TEST_PATHS = tests/m01 tests/m02 tests/m05 tests/synthetic tests/rf
# PT (parallel tests, D6): the one path list of the CI gate line, the pt-equivalence job,
# scripts/pt_accept.py (A1/A2) and `make test-par`. tests/pt/test_pt_nested_env.py (N2)
# asserts that the workflow repeats it literally.
PT_PATHS = tests/m01 tests/m02 tests/m05 tests/platform tests/synthetic tests/rf tests/cs tests/pt
PT_WORKERS ?= 2

.PHONY: help venv install run migrate revision test test-par test-unit test-pg lint type check clean

help:
	@echo "make install    create .venv (Python 3.12) and install the package + dev extras"
	@echo "make run        start the FastAPI app on http://localhost:8000"
	@echo "make migrate    alembic upgrade head against HALOFLOW_MIGRATION_DATABASE_URL"
	@echo "make test       full pytest suite (Postgres tests skip if unconfigured)"
	@echo "make test-par   parallel pytest over PT_PATHS, one disposable cluster per worker"
	@echo "make test-unit  pytest without the Postgres-backed tests"
	@echo "make test-pg    only the Postgres-backed tests"
	@echo "make lint       ruff check"
	@echo "make type       mypy (strict)"
	@echo "make check      lint + type + test, i.e. what CI runs"
	@echo "make clean      remove .venv and tool caches"

$(VENV)/bin/python:
	$(PY) -m venv $(VENV)

venv: $(VENV)/bin/python

install: venv
	$(VENV)/bin/python -m pip install --upgrade pip
	$(VENV)/bin/python -m pip install -e '.[dev]'

run:
	$(LOAD_ENV) $(VENV)/bin/uvicorn haloflow.main:app --reload --port 8000

migrate:
	$(LOAD_ENV) $(VENV)/bin/alembic upgrade head

# usage: make revision m="add work_queue"
revision:
	$(LOAD_ENV) $(VENV)/bin/alembic revision -m "$(m)"

test:
	$(LOAD_ENV) $(VENV)/bin/pytest -q $(TEST_PATHS)

# PT: the parallel run, one disposable PostgreSQL 17 cluster per worker (needs
# HALOFLOW_SYNTHETIC_PG_BIN and HALOFLOW_TEST_DISPOSABLE_CLUSTER=1; the service URL, if any,
# is recorded and ignored).
test-par:
	$(LOAD_ENV) HALOFLOW_TEST_WORKERS=$(PT_WORKERS) $(VENV)/bin/pytest $(PT_PATHS) -n $(PT_WORKERS) --dist loadfile --max-worker-restart=0 -q -rA

test-unit:
	$(LOAD_ENV) $(VENV)/bin/pytest -q -m "not postgres" $(TEST_PATHS)

test-pg:
	$(LOAD_ENV) $(VENV)/bin/pytest -q -m postgres $(TEST_PATHS)

lint:
	$(VENV)/bin/ruff check $(LINT_PATHS)

type:
	$(VENV)/bin/mypy $(TYPE_PATHS)

check: lint type test

clean:
	rm -rf $(VENV) .pytest_cache .mypy_cache .ruff_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
