"""
The worker's repairs to Arelle, against the real Arelle rather than stand-ins.

Opt-in, never in CI: Arelle is an optional tool. SKIPPED unless an interpreter
that has ``arelle-release`` is named:

    RWA_FILER_ARELLE_PYTHON=/path/to/arelle-venv/bin/python \
        uv run pytest packages/rwa-filer/tests/referee/test_real_arelle_repairs.py -q

Unlike ``test_real_arelle.py`` it needs no taxonomy package and takes a second:
it calls the one Arelle function a repair replaces, before and after the
repair, in the interpreter the referee runs Arelle in. ``test_runner.py`` pins
the repairs against stand-ins for Arelle's modules; this pins that the
stand-ins still describe the Arelle that is installed.

A test asserts Arelle's defect as well as the repair. When an Arelle release
fixes the defect, the first assertion fails: that is the signal to re-measure
and drop the repair, not to edit the expectation.

Measured with arelle-release 2.47.5 and 2.48.1.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

import rwa_filer.referee.worker as worker
from rwa_filer.referee import ENV_ARELLE_PYTHON

ARELLE_PYTHON = os.environ.get(ENV_ARELLE_PYTHON)

pytestmark = pytest.mark.skipif(
    not ARELLE_PYTHON, reason=f"set {ENV_ARELLE_PYTHON} (a Python with arelle-release)"
)

#: Run by the Arelle interpreter with the worker's path as its one argument.
#: Prints how many aspects ``orderAspects`` keeps of two dimensions that share
#: a local name — eba_dim:MCB and boe_dim:MCB, both in the Banking Taxonomy —
#: before and after the repair.
ORDER_ASPECTS_PROBE = """
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("referee_worker", sys.argv[1])
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
import arelle.ModelFormulaObject
from arelle.formula import FormulaEvaluator
from arelle.ModelValue import QName
eba = QName("eba_dim", "http://www.eba.europa.eu/xbrl/crr/dict/dim", "MCB")
boe = QName("boe_dim", "http://www.bankofengland.co.uk/data/xbrl/dict/dim", "MCB")
stock = len(FormulaEvaluator.orderAspects({eba, boe}))
worker.repair_order_aspects()
repaired = len(FormulaEvaluator.orderAspects({eba, boe}))
print(json.dumps({"stock": stock, "repaired": repaired}))
"""


def test_arelle_partitions_on_both_dimensions_that_share_a_local_name_once_repaired() -> None:
    """The published ``orderAspects`` keeps one of the two; repaired, it keeps both."""
    # Act
    done = subprocess.run(
        [str(ARELLE_PYTHON), "-I", "-c", ORDER_ASPECTS_PROBE, str(Path(worker.__file__))],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    kept = json.loads(done.stdout.strip().splitlines()[-1])

    # Assert
    assert kept["stock"] == 1, "Arelle no longer drops a same-named dimension: re-measure"
    assert kept["repaired"] == 2
