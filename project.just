# Platform and project recipes for Discord Game Session Knowledge Bot. The project owns this file:
# `copier update` never changes it. The justfile imports it and expects these
# recipes to exist: setup-platforms, fmt, fmt-check, lint, test, build, audit-deps.

# Check the platform tools are installed and fetch dependencies
setup-platforms: setup-python

# Format all code in place
fmt: fmt-python

# Fail if any code is not formatted
fmt-check: fmt-check-python

# Lint and type-check (warnings fail)
lint: lint-python

# Run unit tests
test: test-python

# Build
build: build-python

# Check dependencies for known vulnerabilities (needs network). `just audit` runs this after the secrets scan.
audit-deps: audit-python

# --- Python (.) ---

[working-directory: '.']
setup-python:
    uv --version
    uv sync

# eval/ holds recorded eval artifacts (D18), including the runner that produced them:
# the formatter and autofix leave it as recorded.

[working-directory: '.']
fmt-python:
    uv run ruff format --extend-exclude eval .
    uv run ruff check --fix --extend-exclude eval .

[working-directory: '.']
fmt-check-python:
    uv run ruff format --check --extend-exclude eval .

[working-directory: '.']
lint-python:
    uv run ruff check .
    uv run mypy

[working-directory: '.']
test-python:
    uv run pytest -q

[working-directory: '.']
build-python:
    uv build

[working-directory: '.']
audit-python:
    uv run --with pip-audit pip-audit

# --- Project recipes ---
