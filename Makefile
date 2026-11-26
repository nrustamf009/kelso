PY ?= python3

.PHONY: install test eval dev data verify-audit

install:
	$(PY) -m pip install -e ".[dev,docs]"

test:
	$(PY) -m pytest -q

eval:
	$(PY) eval/run_eval.py

dev:
	PYTHONPATH=services/gateway $(PY) services/mcp-sop/server.py

data:
	$(PY) scripts/generate_incidents.py --n 200 --seed 7 > data/synthetic/incidents.jsonl

verify-audit:
	PYTHONPATH=services/gateway $(PY) -c "from clearway_gateway import AuditLog; print(AuditLog().verify())"
