"""Entry point for ``python -m harness_core.studio.free_suites``.

The suite logic lives in the package's ``__init__``, which ``harness_core.studio`` imports at
start-up. Running this separate module, which nothing imports, keeps ``runpy`` from warning that
the module to execute is already in ``sys.modules``.
"""
import sys

from harness_core.studio.free_suites import main

sys.exit(main())
