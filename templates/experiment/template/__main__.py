"""`.venv/bin/python experiments/<issue>-<slug> --data-snapshot <id>`: the workspace's run (run.py). Python runs a folder by this file."""

import sys

from run import main

sys.exit(main())
