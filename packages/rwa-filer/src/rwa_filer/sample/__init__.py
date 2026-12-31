"""
The sample return — one to open before there is a return of one's own to check.

Pipeline position:
    "Use the sample return"  ->  SAMPLE_PATH, SAMPLE_FIELDS  ->  the open form, like any file

Key responsibilities:
- Name the packaged file and the details a fact table does not carry, which a
  person would otherwise have to make up.

The exposures are made up. Two of its figures are typed wrong on purpose, each in
one of three reporting units whose rows add up to the group's.

References:
- scripts/build_filer_sample.py — how it is made
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

SAMPLE_PATH: Final = Path(__file__).resolve().parent / "sample-return.csv"

#: What the open form is filled in with for it, by field.
SAMPLE_FIELDS: Final = {
    "entity": "5493001KJTIIGC8Y1R12",
    "reference_date": "2027-03-31",
    "module": "PRA001",
    "currency": "GBP",
    "breakdown": "reporting_unit",
    "group_code": "Group",
}
