PY ?= python3

.PHONY: install test eval dev data verify-audit anchor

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

anchor:  ## copy the audit head hash out of the database; in production send it somewhere the DB admin can't edit
	PYTHONPATH=services/gateway $(PY) -c "from clearway_gateway import AuditLog; print(AuditLog().anchor('clearway_audit_anchors.jsonl'))"
