PYTHON := python
VENV := venv
BIN := $(VENV)/bin

PYTHON_TEST_VERSIONS ?= 3.12.12

.PHONY: install lint check clean

$(VENV):
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --upgrade pip

setup-env: $(VENV) 
	$(BIN)/pip install ruff==0.15.4

lint: install
	$(BIN)/ruff check --fix .
	$(BIN)/ruff format .

lint-check: install
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

build-base:
	docker build -t rebel-base -f src/rebel/docker/Dockerfile.base .

integration-test-python: build-base
	docker build -t rebel-test-python -f tests/Dockerfile.integration-tests-python .
	docker run --rm -e PYTHON_TEST_VERSIONS=$(PYTHON_TEST_VERSIONS) rebel-test-python

integration-test-apt: build-base
	docker build -t rebel-test-apt -f tests/Dockerfile.integration-tests-apt .
	docker run rebel-test-apt

clean:
	rm -rf $(VENV)
