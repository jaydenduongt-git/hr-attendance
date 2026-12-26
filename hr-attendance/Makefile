PYTHON ?= $(shell test -x .venv/bin/python && echo .venv/bin/python || echo python3)
RUFF ?= $(shell command -v ruff 2>/dev/null || echo ../../data-platform/ingestion/pmk_dw_preprod/.venv/bin/ruff)

.PHONY: lint test check dq-check sync-skills pic-extract drive-extract daily-morning daily-evening daily export-november local-pic-extract local-daily local-report local-discrepancy

lint:
	"$(RUFF)" check --config ruff.toml src tests
	"$(PYTHON)" -m py_compile src/*.py tests/*.py

test:
	"$(PYTHON)" -m unittest discover -s tests -v

check: lint test

dq-check:
	"$(PYTHON)" -m src.checkDataQuality $(if $(START),--start $(START),) $(if $(END),--end $(END),) $(if $(filter 1 true,$(STRICT)),--strict,)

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

EXPORT_DIR ?= $(HOME)/Documents/pmk_exports
OUT ?=

local-report:
	@mkdir -p "$(EXPORT_DIR)"
	@"$(PYTHON)" -c 'import calendar, datetime, subprocess, sys, zoneinfo; \
tz = zoneinfo.ZoneInfo("Asia/Ho_Chi_Minh"); today = datetime.datetime.now(tz).date(); \
first = today.replace(day=1); prev_end = first - datetime.timedelta(days=1); prev_start = prev_end.replace(day=1); \
s = "$(START)" or prev_start.isoformat(); e = "$(END)" or prev_end.isoformat(); \
out = "$(OUT)" or f"$(EXPORT_DIR)/attendance_payroll_{s}_{e}.xlsx"; \
print(f"[local-report] {s} -> {e} => {out}"); \
sys.exit(subprocess.call(["$(PYTHON)", "-m", "src.exportPayrollReport", s, e, "-o", out]))'

local-discrepancy:
	@test -n "$(HR_FILE)" || { echo "Usage: make local-discrepancy HR_FILE=/path/to/T12_2026_BANG_CHAM_CONG.xlsx [OUT=...]"; exit 2; }
	@mkdir -p "$(EXPORT_DIR)"
	@OUT_PATH="$(OUT)"; if [ -z "$$OUT_PATH" ]; then OUT_PATH="$(EXPORT_DIR)/hr_discrepancy_report_auto.xlsx"; fi; \
	"$(PYTHON)" -m src.comparePayrollDiscrepancy "$(HR_FILE)" $(if $(and $(START),$(END)),$(START) $(END),) -o "$$OUT_PATH"

export-november:
	"$(PYTHON)" -m src.exportPayrollReport 2026-11-01 2026-11-30 -o attendance_payroll_2026-11.xlsx

sync-skills:
	"$(PYTHON)" "../../../../scripts/syncSkills.py" --dest .agents/skills --skills project-discovery python-engineering sql-engineering safe-database-change data-pipeline-analysis contract-and-integration-testing excel-reporting
	"$(PYTHON)" "../../../../scripts/syncSkills.py" --dest .agents/skills --skills project-discovery python-engineering sql-engineering safe-database-change data-pipeline-analysis contract-and-integration-testing excel-reporting --check
