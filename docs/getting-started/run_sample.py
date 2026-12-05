"""Calculate the RWA for the synthetic loan in this directory."""

from datetime import date
from pathlib import Path

from rwa_calc.api import CreditRiskCalc

calculator = CreditRiskCalc(
    data_path=Path(__file__).resolve().parent,
    framework="CRR",
    reporting_date=date(2026, 12, 31),
    log_level="ERROR",
)
validation = calculator.validate()
if not validation.valid:
    raise SystemExit(f"Missing files: {validation.files_missing}")

result = calculator.calculate()
for finding in result.errors:
    print(f"{finding.severity}: {finding.code} {finding.message}")
if not result.success or any(f.severity in {"error", "critical"} for f in result.errors):
    raise SystemExit("Check the findings before using the result.")
print(f"{result.summary.exposure_count} exposure | Total RWA: GBP {result.summary.total_rwa:,.2f}")
