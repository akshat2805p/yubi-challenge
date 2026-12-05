.PHONY: run test bench docker-run

PYTHON ?= python

run:
	$(PYTHON) src/main.py

test:
	$(PYTHON) -m pytest -v

bench:
	$(PYTHON) -m src.cli benchmark --count 10000

docker-run:
	docker build -t yubi-bond-engine . && docker run --rm yubi-bond-engine
