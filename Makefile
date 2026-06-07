# Makefile for capital_gains_cad.py
# Run `make help` to see targets. Override any variable on the command line, e.g.
#   make run-single SYMBOL=AAPL SHARES=5 ACQUIRED=2021-01-04 SOLD=2023-06-01

PYTHON  ?= python3
SCRIPT  ?= capital_gains_cad.py
CSV     ?= transactions.csv
OUT     ?=

# Only pass --out-csv when OUT is set; otherwise the script uses <input>_cad.csv.
OUT_ARG = $(if $(OUT),--out-csv $(OUT),)

# Single-transaction defaults (override on the command line as needed)
SYMBOL   ?= MSFT
SHARES   ?= 10
ACQUIRED ?= 2022-03-15
SOLD     ?= 2024-09-20
BOOK     ?=
PROCEEDS ?=

# Only pass the optional flags when the variables are non-empty.
BOOK_ARG     = $(if $(BOOK),--book-usd $(BOOK),)
PROCEEDS_ARG = $(if $(PROCEEDS),--proceeds-usd $(PROCEEDS),)

.DEFAULT_GOAL := help
.PHONY: help install venv run-single run-est run-csv run-csv-out sample-csv script-help clean

help: ## Show this help
	@echo "capital_gains_cad.py - make targets"
	@echo
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'
	@echo
	@echo "Common overrides: PYTHON SCRIPT CSV OUT SYMBOL SHARES ACQUIRED SOLD BOOK PROCEEDS"

install: ## Install dependencies (yfinance, requests) for $(PYTHON)
	$(PYTHON) -m pip install --upgrade yfinance requests

venv: ## Create .venv and install dependencies into it
	$(PYTHON) -m venv .venv
	.venv/bin/python -m pip install --upgrade pip yfinance requests
	@echo "Activate with: source .venv/bin/activate   (then run make as usual)"

run-single: ## Single transaction with book value + proceeds supplied (set BOOK and PROCEEDS)
	$(PYTHON) $(SCRIPT) --symbol $(SYMBOL) --shares $(SHARES) \
		--acquired $(ACQUIRED) --sold $(SOLD) $(BOOK_ARG) $(PROCEEDS_ARG)

run-est: ## Single transaction with values INFERRED from prices (estimate; no BOOK/PROCEEDS)
	$(PYTHON) $(SCRIPT) --symbol $(SYMBOL) --shares $(SHARES) \
		--acquired $(ACQUIRED) --sold $(SOLD)

run-csv: ## Batch mode over a CSV file (set CSV=path; default $(CSV))
	$(PYTHON) $(SCRIPT) --csv $(CSV)

run-csv-out: ## Batch mode and write a results CSV (set CSV=path, OUT=path; default <input>_cad.csv)
	$(PYTHON) $(SCRIPT) --csv $(CSV) $(OUT_ARG)

sample-csv: ## Write a sample transactions.csv to $(CSV)
	@printf '%s\n' \
		'symbol,shares,acquired,sold,book_usd,proceeds_usd' \
		'MSFT,10,2022-03-15,2024-09-20,2800.00,4300.00' \
		'AAPL,5,2021-01-04,2023-06-01,,' \
		'NVDA,2,2020-05-01,2024-02-01,300,1100' \
		> $(CSV)
	@echo "Wrote sample $(CSV)"

script-help: ## Show the script's own --help
	$(PYTHON) $(SCRIPT) --help

clean: ## Remove venv and Python caches
	rm -rf .venv __pycache__ *.pyc
