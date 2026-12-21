"""
The reader and writer against the Bank of England's own PRA001 sample instance.

Opt-in, never in CI: the sample is the publisher's file and is not
redistributed. SKIPPED unless ``RWA_FILER_BOE_DIR`` names a directory holding
it (``*_PRA001_*.xbrl``, searched recursively):

    RWA_FILER_BOE_DIR=/path/to/downloads \
        uv run pytest packages/rwa-filer/tests/xbrl/test_boe_sample.py -q

This is the strongest evidence short of the regulator's own gateway that the
packaged pack, the reader and the writer agree with the Bank's taxonomy. The
sample holds one fact for every data point of the module — 61,428 of them,
across all 104 tables — in a file this package did not write. If the pack had a
data point wrong, a fact would fail to match (``XBR001``); if the writer put a
member in the wrong place, the rewritten file would not hold the same facts.

The counts are the sample's release's measurements (``tests/releases/<version>/``,
written by ``scripts/build_filer_release.py`` from the same sample). A new
publication is re-measured, never edited in here.
"""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from pack_builders import VALID_LEI
from release_measurements import measurements
from rwa_filer.model import CanonicalReturn
from rwa_filer.release import DEFAULT_PUBLISHER, release_publisher
from rwa_filer.taxonomy.pack import TaxonomyPack, available_packs
from rwa_filer.validate.structure import FINDING_HEADER_INVALID, check_structure
from rwa_filer.xbrl.document import parse_document, read_content
from rwa_filer.xbrl.reader import InstanceReading, _distinct_facts, read_instance
from rwa_filer.xbrl.writer import write_instance

BOE_DIR = os.environ.get("RWA_FILER_BOE_DIR")

pytestmark = pytest.mark.skipif(
    not BOE_DIR, reason="set RWA_FILER_BOE_DIR to a directory holding the BoE PRA001 sample"
)


@pytest.fixture(scope="module")
def sample_path() -> Path:
    found = sorted(Path(BOE_DIR or "").rglob("*_PRA001_*.xbrl"))
    if not found:
        pytest.skip("no *_PRA001_*.xbrl sample instance under RWA_FILER_BOE_DIR")
    return found[0]


@pytest.fixture(scope="module")
def reading(sample_path: Path) -> InstanceReading:
    return read_instance(sample_path)


def test_every_fact_of_the_sample_is_a_data_point_of_the_packaged_pack(
    reading: InstanceReading,
) -> None:
    # Assert — nothing unmatched, nothing orphaned, no rule the gateway enforces broken. The
    # Bank's generator writes the filing indicators last, which rule 1.6.2 only advises against.
    assert [finding.message for finding in reading.findings if finding.is_blocking] == []
    measured = _measured(reading)
    assert reading.facts == measured["facts"]
    assert len(reading.ret.tables) == measured["tables"]
    assert len(reading.ret.indicators or {}) == measured["filing_indicators"]


def test_the_sample_is_structurally_clean_apart_from_its_placeholder_header(
    reading: InstanceReading,
) -> None:
    """The sample's LEI is a placeholder (its date is the release's concern: STR011)."""
    # Act
    findings = check_structure(reading.ret, reading.pack)

    # Assert
    assert {finding.code for finding in findings} == {FINDING_HEADER_INVALID}


def test_rewriting_the_sample_gives_the_same_facts(
    sample_path: Path, reading: InstanceReading
) -> None:
    """Every metric, dimension member, value and decimals — across all 104 tables."""
    # Arrange — a header the structure checks accept; the facts are untouched.
    header = replace(
        reading.ret.header, entity_identifier=VALID_LEI, reference_date=date(2027, 3, 31)
    )
    ret = CanonicalReturn(header, reading.ret.facts, reading.ret.indicators)

    def fact_set(content: bytes) -> set[tuple[object, ...]]:
        facts, _findings = _distinct_facts(parse_document(content), reading.pack)
        return {(f.metric, f.members, f.value, f.text, f.decimals, f.currency) for f in facts}

    # Act
    instance = write_instance(ret, reading.pack)

    # Assert
    assert instance.facts == _measured(reading)["facts"]
    assert len(instance.filing_indicators) == _measured(reading)["filing_indicators"]
    assert fact_set(instance.content) == fact_set(read_content(sample_path))


# ---------------------------------------------------------------------------
# Every packaged module's sample
# ---------------------------------------------------------------------------


def _samples() -> dict[str, Path]:
    """The Bank's sample per packaged module, where present under RWA_FILER_BOE_DIR."""
    found: dict[str, Path] = {}
    for info in available_packs():
        stem = info.module.replace("_", "")
        paths = sorted(Path(BOE_DIR or "").rglob(f"*_{stem}_*.xbrl"))
        if paths:
            found[info.module] = paths[0]
    return found


#: Rules the Bank's own sample for a module breaks. MRL003's names USD as the
#: instrument's currency (column 150) and states its two amounts in EUR.
SAMPLE_BREACHES = {"MRL003": ["3.1"]}


def test_every_packaged_modules_sample_reads_and_rewrites_without_loss() -> None:
    """For each module: no unmatched fact, and the rewritten file holds the same facts.

    This is the test a module must pass to be packaged at all. The samples for
    the modules that are NOT packaged fail it, which is why they are not.
    """
    # Arrange
    samples = _samples()
    if len(samples) < 2:
        pytest.skip("the other modules' sample instances are not under RWA_FILER_BOE_DIR")
    problems: dict[str, str] = {}

    def fact_set(content: bytes, pack: TaxonomyPack) -> dict[tuple[object, ...], str | None]:
        """Each fact, with the currency it is in."""
        facts, _findings = _distinct_facts(parse_document(content), pack)
        return {(f.metric, f.members, f.value, f.text, f.decimals): f.currency for f in facts}

    for module, path in samples.items():
        # Act
        reading = read_instance(path)
        header = replace(
            reading.ret.header,
            entity_identifier=VALID_LEI,
            reference_date=max(reading.pack.info.valid_from, reading.ret.header.reference_date),
        )
        ret = CanonicalReturn(header, reading.ret.facts, reading.ret.indicators)
        broken = [finding.subject for finding in reading.findings if finding.is_blocking]
        if broken != SAMPLE_BREACHES.get(module, []) or check_structure(ret, reading.pack):
            problems[module] = f"breaks {broken}, or has a structure finding"
            continue
        original = fact_set(read_content(path), reading.pack)
        rewritten = fact_set(write_instance(ret, reading.pack).content, reading.pack)
        if set(original) != set(rewritten):
            problems[module] = "the rewritten instance does not hold the same facts"
        elif not broken and original != rewritten:
            problems[module] = "the rewritten instance states a fact in another currency"

    # Assert
    assert problems == {}
    assert set(samples) == {
        info.module
        for info in available_packs()
        if release_publisher(info.version) == DEFAULT_PUBLISHER
    }, "a module of the Bank's has no sample here to be checked against"


def _measured(reading: InstanceReading) -> dict[str, int]:
    """What the sample's own release measured its PRA001 sample as."""
    return measurements(reading.release.version)["samples"]["PRA001"]
