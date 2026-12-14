"""`python -m orchestration.docker_hygiene`: the Docker hygiene of a user-space host account (prune.py), as the user unit pgdt-docker-hygiene.service of
conf/deploy/host_tasks.yaml runs it. A package's __main__ rather than a runnable prune.py: the entry-point hook of .pre-commit-config.yaml admits no
new `__main__` guard, and the unit that starts this is declared in host_tasks.yaml."""
import sys

from orchestration.docker_hygiene.prune import main

sys.exit(main())
