"""
Every Filing Manual rule the reader can see without the taxonomy's schemas.

Pipeline position:
    instance bytes  ->  xbrl.document (what the file holds)
        ->  xbrl.filing_rules (which rules it breaks)  ->  InstanceReading.findings

Why this exists: a file another system wrote is validated here before it is
filed, and the gateway rejects it for its form before it looks at a figure. A
rule the reader does not check is a rejection the filer hears of from the Bank.
Each case below is one rule broken once in a file that is otherwise clean, so
the finding is that rule's and no other's; the clean file is the control.

References:
- BoE XBRL Filing Manual v1.0.1, sections 1 and 2 (MUST rules block; the few
  SHOULD rules checked are warnings and do not)
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pack_builders import VALID_LEI, build_pack
from reader_builders import foreign
from rwa_filer.taxonomy.pack import TaxonomyPack
from rwa_filer.validate.returns import validate_return
from rwa_filer.validate.structure import FINDING_VALUE_TYPE, check_structure
from rwa_filer.xbrl.filing_rules import FINDING_FILING_RULE
from rwa_filer.xbrl.reader import (
    FINDING_FACT_NOT_INDICATED,
    InstanceFormatError,
    InstanceReading,
    read_instance,
)

FACT = '<m:mi1 contextRef="total" unitRef="pounds" decimals="0">1500</m:mi1>'
UNIT = '<unit id="pounds"><measure>iso4217:GBP</measure></unit>'
ENTITY = (
    f'<entity><identifier scheme="http://standards.iso.org/iso/17442">{VALID_LEI}</identifier>'
    "</entity>"
)
PERIOD = "<period><instant>2027-03-31</instant></period>"
MEMBER = '<xbrldi:explicitMember dimension="d:BAS">ba:x1</xbrldi:explicitMember>'
SCENARIO = f"<scenario>{MEMBER}</scenario>"
INDICATOR = '<fi:filingIndicator contextRef="plain">T01.00.01</fi:filingIndicator>'
SCHEMA_REF = "  <link:schemaRef"
XSI = 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'


@pytest.fixture
def pack(tmp_path: Path) -> TaxonomyPack:
    return build_pack(tmp_path / "pack")


def broken(reading: InstanceReading) -> list[tuple[str, str]]:
    """``(code, rule)`` of every finding."""
    return [(finding.code, finding.subject) for finding in reading.findings]


def test_the_control_file_breaks_no_rule(pack: TaxonomyPack) -> None:
    # Act
    reading = read_instance(foreign(), pack=pack)

    # Assert
    assert reading.findings == ()
    assert reading.ret.facts.height == 1


# ---------------------------------------------------------------------------
# MUST rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rule", "extra", "changes"),
    [
        pytest.param(
            "1.6.1",
            "",
            [(INDICATOR, INDICATOR + INDICATOR)],
            id="a-template-indicated-twice",
        ),
        pytest.param(
            "1.6",
            "",
            [(PERIOD, PERIOD + SCENARIO)],
            id="an-indicator-in-a-context-with-a-scenario",
        ),
        pytest.param(
            "1.14",
            "",
            [("<xbrl ", f'<xbrl {XSI} xsi:schemaLocation="urn:a a.xsd" ')],
            id="schema-location",
        ),
        pytest.param(
            "1.14",
            "",
            [("<m:mi1 ", f'<m:mi1 {XSI} xsi:noNamespaceSchemaLocation="a.xsd" ')],
            id="no-namespace-schema-location-on-a-fact",
        ),
        pytest.param("2.1", "", [("<context id", '<context xml:base="." id')], id="xml-base"),
        pytest.param(
            "2.3",
            '<link:schemaRef xlink:type="simple" xlink:href="http://example.test/two.xsd"/>',
            [],
            id="two-schema-refs",
        ),
        pytest.param(
            "2.2",
            "",
            [("http://example.test/xbrl/fws/test/2027-01-01/mod/tst001.xsd", "tst001.xsd")],
            id="a-relative-schema-ref",
        ),
        pytest.param(
            "2.4",
            '<link:linkbaseRef xlink:type="simple" xlink:href="labels.xml"/>',
            [],
            id="linkbase-ref",
        ),
        pytest.param("2.25", "<link:footnoteLink/>", [], id="footnote"),
        pytest.param(
            "2.6",
            f'<context id="total">{ENTITY}{PERIOD}{SCENARIO}</context>',
            [],
            id="two-contexts-with-one-id",
        ),
        pytest.param(
            "2.10",
            "",
            [("2027-03-31", "2027-03-31T00:00:00"), ("2027-03-31<", "2027-03-31T00:00:00<")],
            id="a-period-with-a-time",
        ),
        pytest.param(
            "2.10",
            "",
            [("2027-03-31", "2027-03-31Z"), ("2027-03-31<", "2027-03-31Z<")],
            id="a-period-with-a-time-zone",
        ),
        pytest.param(
            "2.15",
            "",
            [(MEMBER, f"{MEMBER}<m:note>ours</m:note>")],
            id="a-scenario-with-other-content",
        ),
        pytest.param("2.15", "", [(MEMBER, f"{MEMBER} and more")], id="a-scenario-with-text-in-it"),
        pytest.param("2.16", FACT, [], id="the-same-fact-twice"),
        pytest.param("2.18", "", [('decimals="0"', 'decimals="two"')], id="decimals-no-number"),
        pytest.param("2.18", "", [('decimals="0"', 'decimals="2.0"')], id="decimals-no-integer"),
        pytest.param("2.18", "", [('decimals="0"', 'decimals="inf"')], id="decimals-lower-case"),
        pytest.param(
            "2.24",
            "",
            [("<measure>iso4217:GBP</measure>", "<measure>pure</measure>")],
            id="an-amount-in-no-currency",
        ),
        pytest.param(
            "2.24",
            "",
            [("iso4217:GBP<", "iso4217:ZZZ<")],
            id="an-amount-in-a-currency-that-is-none",
        ),
        pytest.param(
            "2.24",
            "",
            [
                (
                    "<measure>iso4217:GBP</measure>",
                    "<measure>iso4217:GBP</measure><measure>m:thousand</measure>",
                )
            ],
            id="an-amount-in-a-scaled-unit",
        ),
        pytest.param(
            "3.2",
            '<m:pi1 contextRef="total" unitRef="pounds" decimals="4">0.5</m:pi1>',
            [],
            id="a-percentage-in-pounds",
        ),
        pytest.param(
            "1.9",
            '<m:mi1 unitRef="pounds" decimals="0">7</m:mi1>',
            [],
            id="a-fact-with-no-context",
        ),
        pytest.param("1.9", UNIT, [], id="two-units-with-one-id"),
    ],
)
def test_a_must_rule_broken_once_is_the_one_finding_and_blocks(
    pack: TaxonomyPack, rule: str, extra: str, changes: list[tuple[str, str]]
) -> None:
    # Act
    reading = read_instance(foreign(extra, *changes), pack=pack)

    # Assert
    assert broken(reading) == [(FINDING_FILING_RULE, rule)]
    (finding,) = reading.findings
    assert finding.is_blocking
    assert finding.positions, "the finding does not say where"
    assert f"rule {rule}" in finding.message


def test_one_fact_in_two_currencies_is_a_repeated_fact_and_a_second_currency(
    pack: TaxonomyPack,
) -> None:
    """Rule 2.16.1: £4 and €4 may be alternatives, equivalents or a mistake."""
    # Arrange
    euros = UNIT.replace("pounds", "euros").replace("GBP", "EUR")

    # Act
    reading = read_instance(foreign(euros + FACT.replace("pounds", "euros")), pack=pack)

    # Assert
    assert broken(reading) == [(FINDING_FILING_RULE, "3.1"), (FINDING_FILING_RULE, "2.16")]
    (position,) = reading.findings[1].positions
    assert position.detail == "an earlier fact reports it in GBP"


def test_xinclude_is_reported(pack: TaxonomyPack) -> None:
    # Arrange
    extra = '<xi:include xmlns:xi="http://www.w3.org/2001/XInclude" href="more.xml"/>'

    # Act
    reading = read_instance(foreign(extra), pack=pack)

    # Assert
    assert broken(reading) == [(FINDING_FILING_RULE, "1.15")]


def test_facts_with_no_filing_indicator_at_all_are_reported(pack: TaxonomyPack) -> None:
    """Rule 1.6(a). The figures are read all the same, so that the rules can be run on them."""
    # Arrange
    text = foreign().decode()
    start, end = text.index("  <fi:fIndicators>"), text.index("</fi:fIndicators>")
    without = text[:start] + text[end + len("</fi:fIndicators>") :]
    without = without.replace('<context id="plain">', '<context id="plain2">')

    # Act
    reading = read_instance(without.encode(), pack=pack)

    # Assert
    assert (FINDING_FILING_RULE, "1.6") in broken(reading)
    assert any(finding.is_blocking for finding in reading.findings)
    assert reading.ret.indicators is None
    assert reading.ret.facts.height == 1


@pytest.mark.parametrize("flag", ["false", "0"])
def test_a_template_marked_not_filed_is_not_filed_however_it_is_written(
    pack: TaxonomyPack, flag: str
) -> None:
    """``filed`` is an ``xs:boolean``, whose ``0`` is false."""
    # Act
    reading = read_instance(
        foreign("", (INDICATOR, INDICATOR.replace(">T", f' fi:filed="{flag}">T'))), pack=pack
    )

    # Assert
    assert reading.ret.indicators == {"T01.00.01": False, "T02.00.01": False}
    assert broken(reading) == [(FINDING_FACT_NOT_INDICATED, "1.7.1")]


def test_the_date_is_still_read_from_a_period_with_a_time(pack: TaxonomyPack) -> None:
    # Act
    reading = read_instance(
        foreign("", ("2027-03-31<", "2027-03-31T00:00:00<"), ("2027-03-31<", "2027-03-31Z<")),
        pack=pack,
    )

    # Assert
    assert reading.ret.header.reference_date.isoformat() == "2027-03-31"


# ---------------------------------------------------------------------------
# SHOULD rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rule", "extra", "changes"),
    [
        pytest.param(
            "2.7", f'<context id="spare">{ENTITY}{PERIOD}</context>', [], id="an-unused-context"
        ),
        pytest.param(
            "2.22",
            UNIT.replace("pounds", "spare").replace("GBP", "EUR"),
            [],
            id="an-unused-unit",
        ),
        pytest.param(
            "2.21",
            f'{UNIT.replace("pounds", "also")}<context id="two">{ENTITY}{PERIOD}<scenario>'
            f"{MEMBER.replace('x1', 'x2')}</scenario></context>"
            f"{FACT.replace('pounds', 'also').replace('total', 'two')}",
            [],
            id="two-units-the-same",
        ),
        pytest.param(
            "1.6.2",
            '<fi:fIndicators><fi:filingIndicator contextRef="plain" fi:filed="false">T03.00.01'
            "</fi:filingIndicator></fi:fIndicators>",
            [],
            id="a-second-set-of-indicators",
        ),
    ],
)
def test_a_should_rule_is_a_warning_that_does_not_stop_a_filing(
    pack: TaxonomyPack, rule: str, extra: str, changes: list[tuple[str, str]]
) -> None:
    # Act
    reading = read_instance(foreign(extra, *changes), pack=pack)
    validation = validate_return(reading.ret, pack, source_findings=reading.findings)

    # Assert
    assert broken(reading) == [(FINDING_FILING_RULE, rule)]
    assert not reading.findings[0].is_blocking
    assert reading.findings[0] in validation.advisories
    assert validation.structure == ()


# ---------------------------------------------------------------------------
# Values as XML Schema writes them
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["1E3", "1_000", "1,000", "INF", "NaN", "0x10", "£5", "- 5"])
def test_a_number_xml_schema_does_not_accept_is_kept_as_written_and_reported(
    pack: TaxonomyPack, text: str
) -> None:
    """Python reads several of these as numbers; ``xs:decimal`` reads none of them."""
    # Act
    reading = read_instance(foreign("", (">1500<", f">{text}<")), pack=pack)

    # Assert
    assert reading.ret.facts.select("value", "text_value").rows() == [(None, text)]
    (finding,) = check_structure(reading.ret, pack)
    assert finding.code == FINDING_VALUE_TYPE


@pytest.mark.parametrize(
    ("text", "value"),
    [("+5", 5.0), (".5", 0.5), ("5.", 5.0), (" 1500\n", 1500.0), ("-0012.50", -12.5)],
)
def test_every_way_xml_schema_writes_a_decimal_is_read(
    pack: TaxonomyPack, text: str, value: float
) -> None:
    # Act
    reading = read_instance(foreign("", (">1500<", f">{text}<")), pack=pack)

    # Assert
    assert reading.findings == ()
    assert reading.ret.facts["value"].to_list() == [value]


@pytest.mark.parametrize(
    ("metric", "attributes", "text", "read"),
    [
        ("ii1", 'unitRef="one" decimals="0"', "12", (12.0, None)),
        ("ii1", 'unitRef="one" decimals="INF"', "12", (12.0, None)),
        # A whole number with a decimal part is not an xs:integer.
        ("ii1", 'unitRef="one" decimals="0"', "12.0", (None, "12.0")),
        ("bi1", "", "1", (None, "true")),
        ("bi1", "", "0", (None, "false")),
        ("bi1", "", "true", (None, "true")),
    ],
)
def test_counts_and_flags_are_read_as_xml_schema_writes_them(
    pack: TaxonomyPack,
    metric: str,
    attributes: str,
    text: str,
    read: tuple[float | None, str | None],
) -> None:
    # Arrange
    typed = '<xbrldi:typedMember dimension="d:OGR"><t:ID>3</t:ID></xbrldi:typedMember>'
    scenario = f"<scenario>{typed}</scenario>" if metric == "ii1" else ""
    extra = f'<context id="here">{ENTITY}{PERIOD}{scenario}</context>' + (
        '<unit id="one"><measure>pure</measure></unit>' if metric == "ii1" else ""
    )
    template = "T04.00.01" if metric == "ii1" else "T06.00.01"
    content = foreign(
        f'{extra}<m:{metric} contextRef="here" {attributes}>{text}</m:{metric}>',
        (INDICATOR, INDICATOR + INDICATOR.replace("T01.00.01", template)),
        ("<xbrl ", f'<xbrl xmlns:t="{pack.namespaces["tst_typ"]}" '),
    )

    # Act
    reading = read_instance(content, pack=pack)

    # Assert
    assert reading.findings == ()
    filed = reading.ret.facts.filter(
        (reading.ret.facts["table"].str.starts_with(template))
        & (reading.ret.facts["column"] != "0005")
    )
    assert filed.select("value", "text_value").rows() == [read]


def test_a_count_rounded_to_two_places_is_reported(pack: TaxonomyPack) -> None:
    """Rule 2.18: a count states 0 or INF. The writer never writes 2; another system may."""
    # Arrange
    typed = '<xbrldi:typedMember dimension="d:OGR"><t:ID>3</t:ID></xbrldi:typedMember>'
    content = foreign(
        f'<context id="here">{ENTITY}{PERIOD}<scenario>{typed}</scenario></context>'
        '<unit id="one"><measure>pure</measure></unit>'
        '<m:ii1 contextRef="here" unitRef="one" decimals="2">12</m:ii1>',
        (INDICATOR, INDICATOR + INDICATOR.replace("T01.00.01", "T04.00.01")),
        ("<xbrl ", f'<xbrl xmlns:t="{pack.namespaces["tst_typ"]}" '),
    )

    # Act
    reading = read_instance(content, pack=pack)

    # Assert
    assert broken(reading) == [(FINDING_FILING_RULE, "2.18")]


# ---------------------------------------------------------------------------
# The encoding (rule 1.4)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("encoding", ["UTF-16", "UTF-16-LE", "ISO-8859-1", "windows-1252"])
def test_a_file_that_is_not_utf_8_is_refused(pack: TaxonomyPack, encoding: str) -> None:
    # Arrange
    text = foreign().decode().replace('encoding="utf-8"', f'encoding="{encoding}"')

    # Act / Assert
    with pytest.raises(InstanceFormatError, match=r"rule 1\.4"):
        read_instance(text.encode(encoding), pack=pack)


def test_a_document_type_cannot_be_hidden_in_another_encoding(pack: TaxonomyPack) -> None:
    """The refusal looks for ``<!DOCTYPE`` in the file's bytes, and UTF-16 spells it otherwise."""
    # Arrange
    text = foreign().decode().replace('<?xml version="1.0" encoding="utf-8"?>\n', "")
    hidden = f"<!DOCTYPE xbrl [<!ENTITY a 'b'>]>\n{text}"

    # Act / Assert
    with pytest.raises(InstanceFormatError):
        read_instance(hidden.encode("utf-16"), pack=pack)


@pytest.mark.parametrize("declared", ["UTF-8", "utf-8", None])
def test_utf_8_is_read_with_or_without_a_byte_order_mark(
    pack: TaxonomyPack, declared: str | None
) -> None:
    # Arrange
    declaration = '<?xml version="1.0" encoding="utf-8"?>'
    text = foreign().decode()
    text = text.replace(
        declaration, declaration.replace("utf-8", declared) if declared else "<?xml version='1.0'?>"
    )

    # Act
    plain = read_instance(text.encode(), pack=pack)
    marked = read_instance(b"\xef\xbb\xbf" + text.encode(), pack=pack)

    # Assert
    assert plain.findings == marked.findings == ()
    assert plain.ret.facts.equals(marked.ret.facts)
