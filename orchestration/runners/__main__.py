"""`python -m orchestration.runners`: the runner pool's scaler (scaler.py), as the user unit pgdt-runner-scaler.service of
conf/deploy/host_tasks.yaml runs it. A package's __main__ rather than a runnable scaler.py: the entry-point hook of
.pre-commit-config.yaml admits no new `__main__` guard, and the unit that starts this is declared in host_tasks.yaml."""
import sys

from orchestration.runners.scaler import main

sys.exit(main())
