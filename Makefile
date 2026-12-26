.PHONY: help install install-pre-commit test test-unit test-architecture test-integration test-benchmarks test-functional perf-baseline coverage coverage-unit coverage-unit-run coverage-unit-report typecheck lint format check architecture-check architecture-revision architecture-version installed-authoring-check agent-plugin-check agent-plugin-package clean

PYTHON ?= python
PERF_ARGS ?=
INSTALLED_AUTHORING_ARGS ?=
AGENT_PLUGIN_ARCHIVE ?= test-artifacts/agent-plugin/datamimic.zip

PACKAGE := datamimic_ce
TESTS := tests_ce
AUTOMATIC_TESTS := $(addprefix $(TESTS)/,unit_tests integration_tests architecture functional_tests conformance scenarios api_tests factory_tests)
CE_COVERAGE_FILES := $(shell find $(PACKAGE) -type f -name '*.py')
COVERAGE_OMIT := $(PACKAGE)/resources/examples/*.py,$(PACKAGE)/resources/demos/**/*.py,$(PACKAGE)/interfaces/demo.py
UNIT_TEST_ARGS ?= $(TESTS)/unit_tests
ARCHKEEL_REVISION := 159c4d5c5521b7d7798f92332c49271f849926ae
ARCHKEEL_VERSION := 5.0.0.dev172+g159c4d5c5
ARCHKEEL_WHEELS := https://github.com/rapiddweller/archkeel/releases/expanded_assets/main-build
ARCHKEEL_PYTHON := 3.11.12
ARCHKEEL_HASHES := --hash=sha256:c94cea3a04bd2f210dd7ae01da862747b88f14a28d68a2986378b8637f3ee5b6 --hash=sha256:ee431204e1d75fd7d3e80b327f0765540ed560c5d6e3df12303d539363f7b4a1
ARCHITECTURE_DIR := test-artifacts/architecture

help:
	@echo "Available targets:"
	@echo "  install           Install project dependencies via uv"
	@echo "  installed-authoring-check  Check an installed wheel in an isolated workspace"
	@echo "  agent-plugin-check  Check native plugin metadata and contained skill resources"
	@echo "  agent-plugin-package  Build the separate agent plugin ZIP"
	@echo "  test              Run automatic test lanes"
	@echo "  test-unit         Run unit tests only"
	@echo "  test-integration  Run integration tests only (benchmarks excluded)"
	@echo "  test-benchmarks   Run the POSIX-only authoring eval oracle"
	@echo "  perf-baseline     Run the repeatable generation speed baseline"
	@echo "  test-functional   Run functional tests only"
	@echo "  coverage          Run tests with coverage report for $(PACKAGE)"
	@echo "  coverage-unit     Run unit tests with complete CE coverage and regression floor"
	@echo "  typecheck         Run mypy against $(PACKAGE)"
	@echo "  lint              Run ruff against $(PACKAGE)"
	@echo "  format            Auto-format code with ruff"
	@echo "  check             Run lint, typecheck, and tests"
	@echo "  test-architecture Run the whole tests_ce/architecture folder (no file is excluded)"
	@echo "  install-pre-commit Install the git hook: ruff format, ruff check and mypy on datamimic_ce"
	@echo "  architecture-check Run native ArchKeel validation"
	@echo "  clean             Remove caches and build artifacts"

install:
	uv sync

installed-authoring-check:
	$(PYTHON) -I "$(CURDIR)/script/check_installed_authoring.py" $(INSTALLED_AUTHORING_ARGS)

agent-plugin-check:
	$(PYTHON) -m pytest -q tests_ce/unit_tests/test_docs/test_agent_plugin.py

agent-plugin-package: agent-plugin-check
	mkdir -p "$(dir $(AGENT_PLUGIN_ARCHIVE))"
	cd plugins && $(PYTHON) -m zipfile -c "$(abspath $(AGENT_PLUGIN_ARCHIVE))" datamimic

install-pre-commit:
	uv tool install --quiet pre-commit
	"$$(uv tool dir --bin)/pre-commit" install

test:
	pytest -q $(AUTOMATIC_TESTS)

test-unit:
	pytest -q $(TESTS)/unit_tests

test-architecture:
	pytest -q $(TESTS)/architecture

test-integration:
	pytest -q $(TESTS)/integration_tests

test-benchmarks:
	pytest -q $(TESTS)/nightly_tests/test_benchmarks

perf-baseline:
	$(PYTHON) benchmarks/generation/run.py $(PERF_ARGS)

test-functional:
	pytest -q $(TESTS)/functional_tests

coverage:
	coverage run -m pytest $(AUTOMATIC_TESTS)
	coverage report --include="$(PACKAGE)/*"
	coverage html --include="$(PACKAGE)/*"

coverage-unit: coverage-unit-run coverage-unit-report

# CI runs this once per shard (UNIT_TEST_ARGS, COVERAGE_FILE) and combines the data files before the report.
coverage-unit-run:
	coverage run --source=$(PACKAGE) -m pytest $(UNIT_TEST_ARGS) -n 0 --durations=20

coverage-unit-report:
	@coverage report --format=total --omit='$(COVERAGE_OMIT)' --fail-under=65.74 $(CE_COVERAGE_FILES)
	@coverage xml --omit='$(COVERAGE_OMIT)' $(CE_COVERAGE_FILES)

typecheck:
	mypy $(PACKAGE)

lint:
	ruff check $(PACKAGE)

format:
	ruff format $(PACKAGE)
	ruff check --fix $(PACKAGE)

check: lint typecheck test

architecture-revision:
	@printf '%s\n' '$(ARCHKEEL_REVISION)'

architecture-version:
	@printf '%s\n' '$(ARCHKEEL_VERSION)'

architecture-check:
	mkdir -p "$(ARCHITECTURE_DIR)"
	: > "$(ARCHITECTURE_DIR)/validation.json"
	# Keep the verifier's own contracts outside the scanned project.
	set -e; verifier_env=$$(mktemp -d); trap 'rm -rf "$$verifier_env"' EXIT; \
	uv venv --allow-existing --python $(ARCHKEEL_PYTHON) "$$verifier_env"; \
	printf '%s\n' 'archkeel==$(ARCHKEEL_VERSION) $(ARCHKEEL_HASHES)' | uv pip install --python "$$verifier_env/bin/python" --reinstall-package archkeel --no-build --no-index --require-hashes --find-links '$(ARCHKEEL_WHEELS)' -r -; \
	status=0; "$$verifier_env/bin/archkeel" validate --json > "$(ARCHITECTURE_DIR)/validation.json" || status=$$?; \
	$(PYTHON) script/check_architecture_budget.py "$(ARCHITECTURE_DIR)/validation.json" architecture-budget.json --revision $(ARCHKEEL_REVISION) --validate-exit $$status

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage coverage.xml
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	find . -type d -name "*.egg-info" -prune -exec rm -rf {} +
