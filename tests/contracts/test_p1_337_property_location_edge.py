"""
Contract: the PS1/26 Art. 154(4A)(b) property-location carrier survives every edge (P1.337).

Pipeline position:
    raw_collateral (property_country_code) -> hierarchy_resolved / hierarchy_exit
        -> classifier_exit -> crm_exit -> re_split_exit -> irb_branch

Why: ``EdgeContract.conform`` strips an undeclared column SILENTLY. Drop the carrier
from any one edge between the hierarchy stage and the IRB branch and the gate in
``engine/irb/adjustments.py`` reads its injected default on every row forever — the
floor stays on everywhere, every test of the default stays green, and the location a
firm supplied is ignored. The default itself is the other half: it must be ``False``
(location not evidenced, floor ON). A ``True`` default would release the floor from
every exposure with no property row, which is the anti-conservative direction.

References:
- PS1/26 Art. 154(4A)(b)
"""

from __future__ import annotations

import polars as pl
import pytest

from rwa_calc.contracts.edges import (
    CLASSIFIER_EXIT_CCR_EDGE,
    CLASSIFIER_EXIT_EDGE,
    CRM_EXIT_CCR_EDGE,
    CRM_EXIT_EDGE,
    HIERARCHY_EXIT_EDGE,
    HIERARCHY_RESOLVED_EDGE,
    IRB_BRANCH_EDGE,
    NON_UK_RESIDENTIAL_SECURITY_COL,
    RAW_TABLE_EDGES,
    RE_SPLIT_EXIT_CCR_EDGE,
    RE_SPLIT_EXIT_EDGE,
    EdgeContract,
)

_EDGES: tuple[EdgeContract, ...] = (
    HIERARCHY_RESOLVED_EDGE,
    HIERARCHY_EXIT_EDGE,
    CLASSIFIER_EXIT_EDGE,
    CLASSIFIER_EXIT_CCR_EDGE,
    CRM_EXIT_EDGE,
    CRM_EXIT_CCR_EDGE,
    RE_SPLIT_EXIT_EDGE,
    RE_SPLIT_EXIT_CCR_EDGE,
    IRB_BRANCH_EDGE,
)


def test_collateral_input_declares_the_property_country() -> None:
    """The loader keeps ``property_country_code``: optional, String, no default."""
    # Arrange / Act
    column = RAW_TABLE_EDGES["collateral"].columns["property_country_code"]

    # Assert
    assert column.dtype == pl.String
    assert column.required is False
    assert column.default is None, "null must mean 'location not supplied', never a code"


@pytest.mark.parametrize("edge", _EDGES, ids=lambda edge: edge.name)
def test_every_edge_to_the_irb_gate_declares_the_carrier_with_a_false_default(
    edge: EdgeContract,
) -> None:
    # Arrange / Act
    column = edge.columns.get(NON_UK_RESIDENTIAL_SECURITY_COL)

    # Assert
    assert column is not None, f"edge '{edge.name}' would strip the carrier"
    assert column.dtype == pl.Boolean
    assert column.default is False, "an absent carrier must keep the floor ON"
    assert column.fill_null_default is True, "a null carrier must keep the floor ON"


def test_a_null_carrier_is_conformed_to_false() -> None:
    """A synthetic row concatenated after the hierarchy reads 'no non-UK evidence'."""
    # Arrange
    edge = IRB_BRANCH_EDGE
    frame = pl.LazyFrame(
        {
            name: pl.Series([None], dtype=column.dtype)
            for name, column in edge.columns.items()
            if column.required or name == NON_UK_RESIDENTIAL_SECURITY_COL
        }
    )

    # Act
    conformed = edge.conform(frame).collect()

    # Assert
    assert conformed[NON_UK_RESIDENTIAL_SECURITY_COL].to_list() == [False]
