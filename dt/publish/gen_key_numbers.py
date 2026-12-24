#!/usr/bin/env python3
"""The published figures' generator, as the pipeline, governance/verify.py and the gates run it: `python dt/publish/gen_key_numbers.py [options]`.

All it does is dt/publish/key_numbers.py's (its usage is that module's docstring); this file only runs it, so that the module can be imported, and
unit-tested, without reading a database.
"""

from dt.publish.key_numbers import main

main()
