PYTHON ?= python3.12
VENV := .venv
BIN := $(VENV)/bin
PORT ?= 8788

.PHONY: setup data dev eval demo test clean

setup:
	uv venv --python $(PYTHON) --allow-existing $(VENV)
	uv pip install --python $(BIN)/python -e ".[dev]"

data:
	$(BIN)/python -c "from realityfork.data.loader import load_retail; con = load_retail('data/retail.duckdb'); print(con.execute('select count(*) from sales').fetchone()[0], 'rows'); con.close()"
	$(BIN)/python -m realityfork.data.inject

dev: setup
	$(BIN)/uvicorn realityfork.api.app:app --host 127.0.0.1 --port $(PORT) --reload

eval: setup
	$(BIN)/python -m eval.run

demo: setup data
	$(BIN)/uvicorn realityfork.api.app:app --host 127.0.0.1 --port $(PORT)

test: setup
	$(BIN)/python -m pytest tests/api -q

clean:
	rm -rf $(VENV)
