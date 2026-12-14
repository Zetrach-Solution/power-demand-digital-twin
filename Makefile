# Sugar over `python -m dt` and the gates. Nothing here has logic of its own —
# a target that does more than name a command is a place for behaviour to hide.

PY ?= .venv/Scripts/python.exe
export PYTHONUTF8 = 1

.PHONY: help verify contracts golden tests reproduce fingerprint handover

help:              ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*##/\t/'

verify:            ## full health check (environment, contracts, key numbers, engine)
	$(PY) governance/verify.py

contracts:         ## invariants only
	$(PY) governance/check_contracts.py

golden:            ## prove the numbers have not moved
	$(PY) governance/golden.py --check

tests:             ## unit tests for dt/core
	$(PY) -m pytest tests/unit -q

reproduce:         ## write a run's reproduce.json    make reproduce RUN=<run_id>
	$(PY) -m dt reproduce --run $(RUN)

fingerprint:       ## current input fingerprint
	$(PY) -m dt fingerprint

handover:          ## verify, plus the checks for taking this project over
	$(PY) governance/verify.py --handover
