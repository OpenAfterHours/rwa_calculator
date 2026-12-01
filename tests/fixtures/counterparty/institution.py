"""
This module creates the institution counterparties ready for testing.

The output will be saved as `institutions.parquet` ready to get picked up within the wider testing
process.

The schemas can be used to support the structure of the outputs of this module.

Institution Risk Weights (SA) per CRE20.16 with UK ECRA deviation:
    CQS 1: 20%
    CQS 2: 30% (UK deviation from Basel 50%)
    CQS 3: 50%
    CQS 4: 100%
    CQS 5: 100%
    CQS 6: 150%
    Unrated: 40%

Short-term exposures (<=3 months) may receive preferential treatment.
"""

from pathlib import Path

import polars as pl

from rwa_calc.data.column_spec import dtypes_of
from rwa_calc.data.schemas import COUNTERPARTY_SCHEMA


def create_institution_counterparties() -> pl.DataFrame:
    """
    Create test institution counterparties covering all CQS risk weight bands.

    Returns:
        pl.DataFrame: Institution counterparties matching COUNTERPARTY_SCHEMA
    """
    from tests.fixtures.ccr.golden_ccr_a1 import _build_cp_001_counterparty

    institutions = [
        # CQS 1 Institutions - 20% Risk Weight
        {
            "counterparty_reference": "INST_UK_001",
            "counterparty_name": "Barclays Bank PLC",
            "entity_type": "institution",
            "country_code": "GB",
            "annual_revenue": None,
            "total_assets": 1_500_000_000_000.0,
            "default_status": False,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        {
            "counterparty_reference": "INST_UK_002",
            "counterparty_name": "HSBC Bank PLC",
            "entity_type": "institution",
            "country_code": "GB",
            "annual_revenue": None,
            "total_assets": 2_000_000_000_000.0,
            "default_status": False,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        {
            "counterparty_reference": "INST_US_001",
            "counterparty_name": "JPMorgan Chase Bank NA",
            "entity_type": "institution",
            "country_code": "US",
            "annual_revenue": None,
            "total_assets": 3_500_000_000_000.0,
            "default_status": False,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        {
            "counterparty_reference": "INST_DE_001",
            "counterparty_name": "Deutsche Bank AG",
            "entity_type": "institution",
            "country_code": "DE",
            "annual_revenue": None,
            "total_assets": 1_300_000_000_000.0,
            "default_status": False,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        # CQS 2 Institution - 30% Risk Weight (UK deviation)
        {
            "counterparty_reference": "INST_UK_003",
            "counterparty_name": "Metro Bank PLC",
            "entity_type": "institution",
            "country_code": "GB",
            "annual_revenue": None,
            "total_assets": 20_000_000_000.0,
            "default_status": False,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        # CQS 3 Institution - 50% Risk Weight
        {
            "counterparty_reference": "INST_IT_001",
            "counterparty_name": "Banca Monte dei Paschi di Siena",
            "entity_type": "institution",
            "country_code": "IT",
            "annual_revenue": None,
            "total_assets": 150_000_000_000.0,
            "default_status": False,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        # CQS 4/5 Institution - 100% Risk Weight
        {
            "counterparty_reference": "INST_TR_001",
            "counterparty_name": "Turkish Development Bank",
            "entity_type": "institution",
            "country_code": "TR",
            "annual_revenue": None,
            "total_assets": 50_000_000_000.0,
            "default_status": False,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        # CQS 6 Institution - 150% Risk Weight
        {
            "counterparty_reference": "INST_XX_001",
            "counterparty_name": "High Risk Regional Bank",
            "entity_type": "institution",
            "country_code": "XX",
            "annual_revenue": None,
            "total_assets": 5_000_000_000.0,
            "default_status": False,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        # Unrated Institution - 40% Risk Weight
        {
            "counterparty_reference": "INST_UR_001",
            "counterparty_name": "Unrated Regional Bank",
            "entity_type": "institution",
            "country_code": "GB",
            "annual_revenue": None,
            "total_assets": 10_000_000_000.0,
            "default_status": False,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        # Investment Firm - regulated
        {
            "counterparty_reference": "INST_UK_004",
            "counterparty_name": "UK Investment Services Ltd",
            "entity_type": "institution",
            "country_code": "GB",
            "annual_revenue": None,
            "total_assets": 500_000_000.0,
            "default_status": False,
            "sector_code": "66.12",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        # Central Counterparty — proprietary (2% RW, CRE54.14)
        {
            "counterparty_reference": "INST_CCP_001",
            "counterparty_name": "LCH Ltd",
            "entity_type": "ccp",
            "country_code": "GB",
            "annual_revenue": None,
            "total_assets": 100_000_000_000.0,
            "default_status": False,
            "sector_code": "66.11",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
            "is_ccp_client_cleared": False,
        },
        # Central Counterparty — client-cleared (4% RW, CRE54.15)
        {
            "counterparty_reference": "INST_CCP_002",
            "counterparty_name": "LCH Ltd (Client Clearing)",
            "entity_type": "ccp",
            "country_code": "GB",
            "annual_revenue": None,
            "total_assets": 100_000_000_000.0,
            "default_status": False,
            "sector_code": "66.11",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
            "is_ccp_client_cleared": True,
        },
        # Defaulted Institution
        {
            "counterparty_reference": "INST_DF_001",
            "counterparty_name": "Defaulted Bank",
            "entity_type": "institution",
            "country_code": "XX",
            "annual_revenue": None,
            "total_assets": 1_000_000_000.0,
            "default_status": True,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        # P1.169 — B31 ECRA short-term institution, CQS 4, DE (non-UK)
        # Used to verify that ECRA short-term RW for CQS 4 = 50% (not 20% — the bug).
        # Art. 120(2) Table 4: residual/original maturity ≤3 months, CQS 4 → 50%.
        {
            "counterparty_reference": "CP-INST-CQS4-ST",
            "counterparty_name": "DE Institution CQS4 Short-Term",
            "entity_type": "institution",
            "country_code": "DE",
            "annual_revenue": None,
            "total_assets": 80_000_000_000.0,
            "default_status": False,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        # P1.169 — B31 ECRA short-term institution, CQS 5, DE (non-UK)
        # Parametric variant: CQS 5 maps to same 50% band under Art. 120(2) Table 4.
        # Both CQS 4 and CQS 5 share the bug (collapsed to 20% in B31_ECRA_SHORT_TERM_RW).
        {
            "counterparty_reference": "CP-INST-CQS5-ST",
            "counterparty_name": "DE Institution CQS5 Short-Term",
            "entity_type": "institution",
            "country_code": "DE",
            "annual_revenue": None,
            "total_assets": 40_000_000_000.0,
            "default_status": False,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
        },
        # CRR-D15 — institution counterparty for covered-bond repo-style CRM scenario.
        # CQS 2 drives borrower RW = 50% under CRR Art. 120 Table 3 (standard band).
        # apply_fi_scalar=False: no FI correlation scalar on this exposure.
        {
            "counterparty_reference": "CP_D15",
            "counterparty_name": "RepoCounterparty Bank Plc",
            "entity_type": "institution",
            "country_code": "GB",
            "annual_revenue": None,
            "total_assets": None,
            "default_status": False,
            "sector_code": "64.19",
            "apply_fi_scalar": False,
            "is_managed_as_retail": False,
            "institution_cqs": 2,
        },
    ]

    df = pl.concat(
        [
            pl.DataFrame(institutions, schema=dtypes_of(COUNTERPARTY_SCHEMA)),
            _build_cp_001_counterparty().collect(),
        ]
    )
    # eca_score: null for all institution rows — ECA scores apply only to sovereigns
    # (CRR Art. 137(1)).  Column added here until engine-implementer registers it
    # in COUNTERPARTY_SCHEMA so pl.concat in generate_all.py sees consistent schemas.
    return df.with_columns(pl.lit(None).cast(pl.Int8).alias("eca_score"))


def save_institution_counterparties(output_dir: Path | None = None) -> Path:
    """
    Create and save institution counterparties to parquet format.

    Args:
        output_dir: Directory to save the parquet file. Defaults to fixtures directory.

    Returns:
        Path: Path to the saved parquet file
    """
    if output_dir is None:
        output_dir = Path(__file__).parent

    df = create_institution_counterparties()
    output_path = output_dir / "institution.parquet"
    df.write_parquet(output_path)

    return output_path


if __name__ == "__main__":
    output_path = save_institution_counterparties()
    print(f"Saved institution counterparties to: {output_path}")

    # Display the data for verification
    df = pl.read_parquet(output_path)
    print(f"\nCreated {len(df)} institution counterparties:")
    print(df)
