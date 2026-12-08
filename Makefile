PYTHON ?= python3
RUFF ?= $(shell command -v ruff 2>/dev/null || echo ../data-platform/ingestion/pmk_dw_preprod/.venv/bin/ruff)

.PHONY: lint test check sync-skills

lint:
	"$(RUFF)" check --config ruff.toml src tests
	"$(PYTHON)" -m py_compile src/*.py tests/*.py

test:
	"$(PYTHON)" -m unittest discover -s tests -v

check: lint test

sync-skills:
	"$(PYTHON)" "../../../../scripts/sync_skills.py" --dest .agents/skills --skills project-discovery python-engineering sql-engineering safe-database-change data-pipeline-analysis contract-and-integration-testing
	"$(PYTHON)" "../../../../scripts/sync_skills.py" --dest .agents/skills --skills project-discovery python-engineering sql-engineering safe-database-change data-pipeline-analysis contract-and-integration-testing --check
