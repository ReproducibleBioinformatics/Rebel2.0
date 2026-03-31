PYTHON := python
VENV := venv
BOOTSTRAPVENV := bootstrap-venv
BIN := $(VENV)/bin
BOOTSTRAP_BIN := $(BOOTSTRAPVENV)/bin

PYTHON_TEST_VERSIONS ?= 3.12.13

.PHONY: setup-env lint lint-check build-base build-test-python build-test-apt \
        run-test-python run-test-apt integration-test-python integration-test-apt \
        clean build-freeze run-freeze build-bootstrap-venv

$(VENV):
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --upgrade pip

$(BOOTSTRAPVENV):
	$(PYTHON) -m venv $(BOOTSTRAPVENV)
	$(BOOTSTRAP_BIN)/pip install --upgrade pip

setup-env: $(VENV)
	$(BIN)/pip install ruff==0.15.4

lint: setup-env
	$(BIN)/ruff check --fix .
	$(BIN)/ruff format .

lint-check: setup-env
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

build-base:
	docker build -t rebel-base -f src/rebel/docker/Dockerfile.base .

build-test-python: build-base
	docker build -t rebel-test-python -f tests/Dockerfile.integration-tests-python .

build-test-apt: build-base
	docker build -t rebel-test-apt -f tests/Dockerfile.integration-tests-apt .

build-freeze: build-base
	docker build -t rebel-freeze -f src/rebel/docker/Dockerfile.freeze .

build-bootstrap-venv: $(BOOTSTRAPVENV)
	$(BOOTSTRAP_BIN)/pip install -e .

run-test-python:
	docker run --rm -e PYTHON_TEST_VERSIONS=$(PYTHON_TEST_VERSIONS) rebel-test-python

run-test-apt:
	docker run --rm rebel-test-apt

run-freeze: build-freeze
	docker run --rm \
		-v $(shell pwd)/builds/config.json:/config/config.json \
		-v $(shell pwd)/builds:/bundle \
		rebel-freeze

integration-test-python: build-test-python run-test-python
integration-test-apt: build-test-apt run-test-apt

clean:
	rm -rf $(VENV)
