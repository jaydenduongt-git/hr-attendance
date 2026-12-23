PYTHON ?= $(shell test -x .venv/bin/python && echo .venv/bin/python || echo python3)
RUFF ?= $(shell command -v ruff 2>/dev/null || echo ../data-platform/ingestion/pmk_dw_preprod/.venv/bin/ruff)

.PHONY: lint test check sync-skills pic-extract drive-extract daily-morning daily-evening daily export-november local-pic-extract local-daily

lint:
	"$(RUFF)" check --config ruff.toml src tests
	"$(PYTHON)" -m py_compile src/*.py tests/*.py

test:
	"$(PYTHON)" -m unittest discover -s tests -v

check: lint test

pic-extract:
	"$(PYTHON)" -m src.extractScheduleFromPic

drive-extract:
	"$(PYTHON)" -m src.extractScheduleFromDriveExcel $(if $(WEEK),--week $(WEEK),) --map-employees $(if $(filter 1 true,$(WRITE)),--write-db,)

daily-morning:
	"$(PYTHON)" -m src.runAttendanceDaily --phase morning

daily-evening:
	"$(PYTHON)" -m src.runAttendanceDaily --phase evening

daily:
	"$(PYTHON)" -m src.runAttendanceDaily --phase all

local-pic-extract: pic-extract
local-daily: daily

export-november:
	"$(PYTHON)" -m src.exportPayrollReport 2026-11-01 2026-11-30 -o attendance_payroll_2026-11.xlsx

sync-skills:
	"$(PYTHON)" "../../../../scripts/syncSkills.py" --dest .agents/skills --skills project-discovery python-engineering sql-engineering safe-database-change data-pipeline-analysis contract-and-integration-testing excel-reporting
	"$(PYTHON)" "../../../../scripts/syncSkills.py" --dest .agents/skills --skills project-discovery python-engineering sql-engineering safe-database-change data-pipeline-analysis contract-and-integration-testing excel-reporting --check
