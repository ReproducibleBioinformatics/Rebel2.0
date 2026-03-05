PYTHON := python
VENV := venv
BIN := $(VENV)/bin

.PHONY: install lint check clean

(VENV):
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --upgrade pip

install: $(VENV) 
	$(BIN)/pip install ruff==0.15.4

lint: install
	$(BIN)/ruff check --fix .
	$(BIN)/ruff format .

check: install
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

clean:
	rm -rf $(VENV)
