"""Contract variants and expected PRA001 cells for UK commercial banking products."""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pra001-100-scenarios"))
import scenarios as prior
from scenarios import (
    AS_OF,
    CORP_RW,
    SA,
    Case,
    Cell,
    issued,
    line,
    loan,
    mapping,
    party,
    provision,
    rating,
)


@dataclass(frozen=True)
class Product:
    name: str
    category: str
    source: str
    rule: str
    origin: str = "New"


def fact(row, column, value, sheet="0001", sparse=False):
    return Cell(SA, sheet, row, column, value, sparse)


# Three letter-of-credit encodings, and bid/tender terminology, describe overlapping
# products. Keep the economically distinct contracts and their actual raw encodings visible.
TRADE = [
    ("Bank acceptance", "ACCEPTANCE", 1, "Accepted bill"),
    ("Financial guarantee issued", "FINANCIAL_GUARANTEE", 1, "Guarantee of a debt payment"),
    ("Aval", "AVAL", 1, "Bank guarantees payment of a bill"),
    ("Endorsement of a bill", "ENDORSEMENT", 1, "No other bank or investment firm named"),
    ("Financial standby letter of credit", "STANDBY_LC_CREDIT_SUBSTITUTE", 1, "Payment substitute"),
    (
        "Factoring facility with recourse",
        "FACTORING_FACILITY",
        1,
        "Transaction with seller recourse",
    ),
    (
        "Invoice discount facility with recourse",
        "INVOICE_DISCOUNT_FACILITY",
        1,
        "Transaction with seller recourse",
    ),
    (
        "Documentary letter of credit",
        "DOCUMENTARY_CREDIT",
        0.2,
        "Short-term self-liquidating goods movement",
    ),
    (
        "Shipment-secured documentary credit",
        "DOCUMENTARY_CREDIT_SHIPMENT_SECURED",
        0.2,
        "Goods shipment is collateral",
    ),
    ("Trade letter of credit", "TRADE_LC", 0.2, "Short-term self-liquidating goods movement"),
    ("Shipping guarantee", "SHIPPING_GUARANTEE", 0.2, "Transaction-related delivery undertaking"),
    ("Customs bond", "CUSTOMS_BOND", 0.2, "Transaction-related customs obligation"),
    ("Tax bond", "TAX_BOND", 0.2, "Transaction-related tax obligation"),
    ("Performance bond", "PERFORMANCE_BOND", 0.2, "Non-financial contract performance"),
    ("Warranty bond", "WARRANTY", 0.2, "Warranty for contractual performance"),
    ("Tender or bid bond", "TENDER_BOND", 0.2, "Tender obligation"),
    ("Advance payment guarantee", "ADVANCE_PAYMENT_GUARANTEE", 0.2, "Contractual advance refund"),
    ("Retention guarantee", "RETENTION_GUARANTEE", 0.2, "Construction retention"),
    (
        "Performance standby letter of credit",
        "STANDBY_LC_NON_CREDIT_SUBSTITUTE",
        0.2,
        "Non-credit substitute",
    ),
    ("Note issuance facility", "note_issuance", 0.5, "Note issuance commitment"),
    (
        "Revolving underwriting facility",
        "revolving_underwriting",
        0.5,
        "Revolving underwriting commitment",
    ),
]


def trade():
    for name, code, ccf, contract in TRADE:
        for scenario, q, scra in [
            ("Outstanding", 2, 0),
            ("Provision against an unrated obligor", None, 60_000),
        ]:
            ref = "C"
            # Contract-specific provision is deducted from nominal before conversion.
            nominal = 900_000
            actual_code = "BID_BOND" if code == "TENDER_BOND" and scra else code
            commitment = ccf == 0.5 or code in {"FACTORING_FACILITY", "INVOICE_DISCOUNT_FACILITY"}
            item = issued(ref, "BUYER", nominal, actual_code, is_obs_commitment=commitment)
            if ccf == 0.5:
                item.update(obs_product=None, risk_type="MR")
            book = {"counterparties": [party("BUYER")], "contingents": [item]}
            if q:
                book["ratings"] = [rating("BUYER", q)]
            if scra:
                book["provisions"] = [provision("SCRA", "contingent", ref, scra)]
            net = nominal - scra
            ead = net * ccf
            rwa = ead * CORP_RW[q]
            column = {1: "0190", 0.5: "0180", 0.2: "0170"}[ccf]
            extra = [
                fact("0080", "0200", ead, "0008"),
                fact("0080", column, net, "0008"),
                fact("0080", "0220", rwa, "0008"),
            ]
            yield (
                Product(
                    name,
                    "Trade and undertakings",
                    "Trade; Guarantees" if ccf != 0.5 else "Capital markets",
                    "111 Table A1; 122",
                ),
                Case(
                    name,
                    scenario,
                    {
                        "contract": contract,
                        "code": actual_code,
                        "nominal": nominal,
                        "scra": scra,
                        "ccf": ccf,
                        "obligor_cqs": q,
                    },
                    book,
                    ead,
                    rwa,
                    extra,
                ),
            )


# Each entry specifies the enforceable obligor and the carrying value. Commodity inventory,
# plant and invoices confer no financial-collateral discount in these SA cases.
FUNDED = [
    ("Business term loan", "term_loan", "Operating company", 1_200_000, "Borrowing"),
    (
        "Acquisition loan",
        "acquisition_loan",
        "Acquisition borrower with full corporate recourse",
        4_800_000,
        "Lending",
    ),
    (
        "Corporate bridge loan",
        "bridge_loan",
        "Corporate recourse, no qualifying property security",
        2_350_000,
        "Lending",
    ),
    ("Import loan", "import_finance", "Importer after payment to supplier", 480_000, "Trade"),
    (
        "Pre-shipment export loan",
        "pre_shipment_finance",
        "Exporter before shipment",
        620_000,
        "Trade",
    ),
    (
        "Post-shipment export loan",
        "post_shipment_finance",
        "Exporter retains full recourse",
        730_000,
        "Trade",
    ),
    (
        "Approved payables finance",
        "payables_finance",
        "Buyer has unconditionally approved invoice",
        550_000,
        "Trade",
    ),
    (
        "Inventory finance",
        "stock_finance",
        "Operating company, inventory security only",
        2_110_000,
        "Finance selector",
    ),
    (
        "Hire purchase",
        "hire_purchase",
        "Hirer, receivable at carrying value, no separate residual",
        180_000,
        "Asset finance",
    ),
    (
        "Merchant settlement advance",
        "merchant_advance",
        "Established unsecured merchant receivable",
        95_000,
        "Payments",
    ),
]


def funded():
    for name, code, obligor, amount, source in FUNDED:
        for scenario, q, scra in [
            ("Performing rated borrower", 2, 0),
            ("Specific credit adjustment on unrated borrower", None, round(amount * 0.08)),
        ]:
            book = {
                "counterparties": [party("CP")],
                "loans": [loan("L", "CP", amount, product_type=code)],
            }
            if q:
                book["ratings"] = [rating("CP", q)]
            if scra:
                book["provisions"] = [provision("P", "loan", "L", scra)]
            ead = amount - scra
            rwa = ead * CORP_RW[q]
            yield (
                Product(name, "Funded lending", source, "111(1)(a); 122"),
                Case(
                    name,
                    scenario,
                    {"obligor": obligor, "gross": amount, "scra": scra, "obligor_cqs": q},
                    book,
                    ead,
                    rwa,
                    [fact("0070", "0200", ead, "0008"), fact("0070", "0220", rwa, "0008")],
                ),
            )


def leases():
    name = "Finance lease rentals"
    for years, rate, provision_gbp in [(3, 0.04, 0), (5, 0.075, 25_000)]:
        annual = 145_000
        pv = sum(annual / (1 + rate) ** period for period in range(1, years + 1))
        book = {
            "counterparties": [party("LESSEE")],
            "loans": [loan("LEASE", "LESSEE", pv, product_type="finance_lease")],
        }
        if provision_gbp:
            book["provisions"] = [provision("P", "loan", "LEASE", provision_gbp)]
        ead = pv - provision_gbp
        yield (
            Product(name, "Asset finance", "Asset finance", "134(7); 111; 122"),
            Case(
                name,
                f"{years} annual rentals discounted at {rate:.1%}",
                {
                    "annual_rental": annual,
                    "years": years,
                    "rate": rate,
                    "scra": provision_gbp,
                    "residual": 0,
                },
                book,
                ead,
                ead,
                [fact("0070", "0200", ead, "0008")],
            ),
        )


def lines():
    for name, code, limit, source in [
        ("Business overdraft", "overdraft", 540_000, "Finance selector"),
        ("Business credit card", "credit_card", 135_000, "Borrowing"),
        ("Corporate charge card", "charge_card", 185_000, "Borrowing"),
        ("Revolving credit facility", "revolving_credit_facility", 2_850_000, "Lending"),
        ("Asset-based borrowing-base line", "borrowing_base", 1_540_000, "Finance selector"),
    ]:
        for scenario, draw_fraction, ccf in [
            ("Committed, lightly drawn", 0.25, 0.4),
            ("Unconditionally cancellable, mostly drawn", 0.8, 0.1),
            ("Fully drawn committed limit", 1, 0.4),
        ]:
            draw = round(limit * draw_fraction)
            risk = "LR" if ccf == 0.1 else "OC"
            book = {
                "counterparties": [party("CP")],
                "facilities": [
                    line(
                        "CAP", "CP", limit, product_type=code, risk_type=risk, committed=ccf != 0.1
                    )
                ],
                "loans": [loan("DRAW", "CP", draw, product_type=code)],
                "facility_mappings": [mapping("CAP", "DRAW", "loan")],
            }
            off = (limit - draw) * ccf
            yield (
                Product(name, "Limits and cards", source, "111 Table A1; 122"),
                Case(
                    name,
                    scenario,
                    {
                        "legal_limit": limit,
                        "outstanding": draw,
                        "commitment_ccf": ccf,
                        "risk_type": risk,
                    },
                    book,
                    draw + off,
                    draw + off,
                    [fact("0070", "0200", draw, "0008"), fact("0080", "0200", off, "0008", True)],
                ),
            )


def real_estate():
    for name, typ, dependent, adc, variants, rule in [
        (
            "Corporate buy-to-let mortgage",
            "residential",
            True,
            False,
            [(0.5, 0.30, None, False), (0.9, 0.60, None, False)],
            "124E; 124G Table 6B",
        ),
        (
            "Commercial investment mortgage",
            "commercial",
            True,
            False,
            [(0.8, 1, None, False), (0.85, 1.10, None, False)],
            "124E; 124I",
        ),
        (
            "Owner-occupied business mortgage",
            "commercial",
            False,
            False,
            [(0.7, 0.60, 2, False), (0.85, 1, None, False)],
            "124E(6); 124H(3)",
        ),
        (
            "Property development finance",
            "residential",
            True,
            True,
            [(0.65, 1.5, None, False), (0.7, 1, None, True)],
            "124K(1) and (2)",
        ),
    ]:
        for ltv, rw, q, presold in variants:
            value = 4_000_000
            draw = value * ltv
            book = {
                "counterparties": [party("SPV") | {"borrower_income_currency": "GBP"}],
                "loans": [
                    loan(
                        "L",
                        "SPV",
                        draw,
                        product_type="development_finance" if adc else "mortgage",
                        is_under_construction=adc,
                        has_income_cover=dependent,
                    )
                ],
                "collateral": [
                    {
                        "collateral_reference": "PROPERTY",
                        "collateral_type": "real_estate",
                        "currency": "GBP",
                        "market_value": value,
                        "nominal_value": value,
                        "valuation_type": "market",
                        "valuation_date": AS_OF,
                        "beneficiary_type": "loan",
                        "beneficiary_reference": "L",
                        "property_type": typ,
                        "property_ltv": ltv,
                        "is_qualifying_re": True,
                        "is_income_producing": dependent,
                        "is_adc": adc,
                        "is_presold": presold,
                        "is_eligible_financial_collateral": False,
                        "is_eligible_irb_collateral": True,
                    }
                ],
            }
            if q:
                book["ratings"] = [rating("SPV", q)]
            yield (
                Product(name, "Property", "Property", rule),
                Case(
                    name,
                    f"{ltv:.0%} LTV, {rw:.0%} statutory weight",
                    {
                        "draw": draw,
                        "property": value,
                        "rental_dependence": dependent,
                        "adc": adc,
                        "qualifying_presales": presold,
                        "prudent_underwriting": adc,
                        "substantial_equity": False,
                        "borrower_cqs": q,
                    },
                    book,
                    draw,
                    draw * rw,
                    [fact("0070", "0200", draw), fact("0070", "0220", draw * rw)],
                ),
            )


def specialised():
    for name, code, variants in [
        (
            "Project finance",
            "project_finance",
            [
                ("pre_operational", 1.30, 0),
                ("operational", 1, 0),
                ("high_quality_operational", 0.80, 0),
            ],
        ),
        ("Object finance", "object_finance", [(None, 1, 0), (None, 1, 300_000)]),
        ("Commodities finance", "commodities_finance", [(None, 1, 0), (None, 1, 450_000)]),
    ]:
        for phase, rw, scra in variants:
            amount = 9_000_000
            book = {
                "counterparties": [party("SPV", kind="specialised_lending")],
                "loans": [loan("L", "SPV", amount, product_type=code)],
                "specialised_lending": [
                    {
                        "counterparty_reference": "SPV",
                        "sl_type": code,
                        "project_phase": phase,
                        "slotting_category": "strong",
                        "is_hvcre": False,
                    }
                ],
            }
            if scra:
                book["provisions"] = [provision("P", "loan", "L", scra)]
            ead = amount - scra
            yield (
                Product(name, "Specialised lending", "Lending", "122A; 122B"),
                Case(
                    name,
                    phase or ("Provisioned" if scra else "Performing"),
                    {
                        "type": code,
                        "unrated_issue": True,
                        "phase": phase,
                        "gross": amount,
                        "scra": scra,
                    },
                    book,
                    ead,
                    ead * rw,
                    [fact("0070", "0200", ead), fact("0070", "0220", ead * rw)],
                ),
            )


def deposits():
    for name, code, deposit, source in [
        ("Business current account", "current_account", 180_000, "Accounts"),
        ("Business savings or term deposit", "term_deposit", 340_000, "Deposits"),
        ("Cash pooling and balance set-off", "pool_balance", 510_000, "Liquidity"),
    ]:
        for shared in [False, True]:
            draw = 850_000
            book = {
                "counterparties": [party("CP")],
                "loans": [
                    loan("DRAW", "CP", draw, netting_agreement_reference="A"),
                    loan(
                        "CREDIT",
                        "CP",
                        -deposit,
                        product_type=code,
                        netting_agreement_reference="A" if shared else "B",
                    ),
                ],
            }
            offset = deposit if shared else 0
            ead = draw - offset
            yield (
                Product(name, "Cash and liquidity", source, "195; 205; 219"),
                Case(
                    name,
                    "Enforceable same-agreement set-off"
                    if shared
                    else "Credit balance outside loan agreement",
                    {"loan": draw, "bank_liability": deposit, "common_eligible_agreement": shared},
                    book,
                    ead,
                    ead,
                    [fact("0070", "0200", ead), fact("0070", "0035", -offset, sparse=True)],
                ),
            )


def complex_contracts():
    for name, factory, indices, source, rule in [
        ("Syndicated facility participation", prior.syndicated, [0, 4, 6], "Lending", "111"),
        ("Connected SME lending group", prior.lending_groups, [0, 3, 8], "Lending", "122; 123"),
        (
            "Received portfolio guarantee",
            prior.portfolio_guarantees,
            [0, 3, 9],
            "Guarantees",
            "194; 213; 215; 235",
        ),
        (
            "Overlapping credit protection",
            prior.overlapping,
            [0, 3, 8],
            "Guarantees",
            "193; 194; 235",
        ),
        (
            "Shared multi-borrower facility",
            prior.shared_facilities,
            [0, 1, 5, 6],
            "Lending",
            "111; 166D",
        ),
        (
            "Advanced IRB corporate facility",
            prior.advanced_facilities,
            [0, 3, 7],
            "Lending",
            "153; 166D",
        ),
        (
            "Purchased receivables with dilution risk",
            prior.receivables,
            [0, 4, 7],
            "Trade",
            "153; 157; 166",
        ),
        (
            "Interbank confirmation of goods letters of credit",
            prior.institutions,
            [2, 3, 5],
            "Trade",
            "120; 121",
        ),
    ]:
        cases = list(factory())
        for i in indices:
            yield (
                Product(name, "Structured contracts", source, rule, "Prior suite replay"),
                cases[i],
            )


def markets():
    for name, kind, code, source in [
        ("Deliverable FX forward", "fx", "forward", "Markets"),
        ("FX option", "fx", "option", "Markets"),
        ("Interest rate swap", "interest_rate", "swap", "Markets"),
        ("Oil price forward", "commodity", "OIL_GAS", "Markets"),
        ("Electricity price swap", "commodity", "ELECTRICITY", "Markets"),
    ]:
        for v in [-25_000, 45_000]:
            n = 1_000_000
            t = 2 if v < 0 else 3
            trade = {
                "trade_id": "T",
                "netting_set_id": "NS",
                "transaction_type": "derivative",
                "asset_class": kind,
                "currency": "GBP",
                "notional": n,
                "start_date": AS_OF,
                "maturity_date": AS_OF + timedelta(days=365 * t),
                "mtm_value": v,
            }
            book = {
                "counterparties": [party("CP") | {"counterparty_type": "non_financial"}],
                "trades": [trade],
            }
            if kind == "fx":
                trade.update(
                    currency="GBP", notional=n, currency_leg2="USD", notional_leg2=1_250_000
                )
                book["fx_rates"] = [{"currency_from": "USD", "currency_to": "GBP", "rate": 0.8}]
                delta = 1
                if code == "option":
                    call = v > 0
                    trade.update(
                        option_type="call" if call else "put",
                        option_strike=0.8,
                        option_underlying_price=0.8,
                    )
                    # At the money, d1 = sigma * sqrt(T) / 2. FX supervisory volatility is 15%.
                    prob = (1 + math.erf(0.15 * math.sqrt(t) / (2 * math.sqrt(2)))) / 2
                    delta = prob if call else prob - 1
                addon = 0.04 * n * abs(delta)
            elif kind == "interest_rate":
                addon = 0.005 * n * -math.expm1(-0.05 * t * 365 / 365.25) / 0.05
            else:
                trade.update(
                    market_price=100,
                    number_of_units=10_000,
                    commodity_type=code,
                    commodity_reference=code,
                )
                addon = n * (0.4 if code == "ELECTRICITY" else 0.18)
            multiplier = min(1.0, 0.05 + 0.95 * math.exp(v / (1.9 * addon)))
            ead = max(v, 0) + multiplier * addon
            yield (
                Product(name, "Treasury hedging", source, "274 to 280"),
                Case(
                    name,
                    f"{t} years, {'positive' if v > 0 else 'negative'} MtM",
                    {
                        "mtm": v,
                        "years": t,
                        "addon": addon,
                        "multiplier": multiplier,
                        "alpha": 1,
                        "settlement_currency": "GBP",
                    },
                    book,
                    ead,
                    ead,
                    [
                        fact("0110", "0200", ead),
                        Cell("OF07.00.01.02", "0001", "0010", "0210", ead),
                        Cell("OF07.00.01.02", "0008", "0110", "0211", ead),
                    ],
                    expected_warnings=frozenset({"CCR030"}),
                ),
            )


def catalogue():
    for factory in (
        trade,
        funded,
        leases,
        lines,
        real_estate,
        specialised,
        deposits,
        markets,
        complex_contracts,
        additional_lending,
        protected_lending,
        sfts,
        fx_swaps,
        residuals,
        agency_controls,
    ):
        yield from factory()


def additional_lending():
    # Supply the obligor on the actual claim. Retained agency roles alone add no claim.
    cases = [
        (
            "Selective invoice purchase",
            "invoice_purchase",
            "Invoice debtor, disclosed non-recourse sale",
            360_000,
            "Trade",
        ),
        (
            "Dealer floorplan finance",
            "floorplan",
            "Dealer, vehicle stock only",
            1_640_000,
            "Asset finance",
        ),
        ("Distributor finance", "distributor", "Distributor after delivery", 610_000, "Trade"),
        (
            "Reserve-based lending",
            "reserve_lending",
            "Operating company, oil reserves only",
            3_850_000,
            "Lending",
        ),
        (
            "Agricultural working capital",
            "agri_finance",
            "Farming company, livestock security only",
            930_000,
            "Finance selector",
        ),
        (
            "Premium finance",
            "premium_finance",
            "Commercial insurance policyholder",
            250_000,
            "Finance selector",
        ),
        (
            "Payment clearing overdraft",
            "clearing_credit",
            "Customer with outstanding daylight draw at cut-off",
            163_000,
            "Payments",
        ),
        (
            "Sale and finance leaseback",
            "sale_leaseback",
            "Seller-lessee, discounted contractual rentals, no residual",
            2_945_000,
            "Asset finance",
        ),
    ]
    for name, code, obligor, amount, source in cases:
        for currency, q in [("GBP", 3), ("EUR", None)]:
            fx = 1 if currency == "GBP" else 0.84
            book = {
                "counterparties": [party("CP")],
                "loans": [loan("L", "CP", amount, currency, product_type=code)],
            }
            if q:
                book["ratings"] = [rating("CP", q)]
            if currency != "GBP":
                book["fx_rates"] = [{"currency_from": currency, "currency_to": "GBP", "rate": fx}]
            ead = amount * fx
            rwa = ead * CORP_RW[q]
            yield (
                Product(name, "Funded lending", source, "111; 122; 134(7) for lease rentals"),
                Case(
                    name,
                    "Sterling rated debtor" if q else "Euro exposure to unrated debtor",
                    {
                        "obligor": obligor,
                        "nominal": amount,
                        "currency": currency,
                        "gbp_spot": fx,
                        "cqs": q,
                    },
                    book,
                    ead,
                    rwa,
                    [fact("0070", "0200", ead, "0008"), fact("0070", "0220", rwa, "0008")],
                ),
            )


def protected_lending():
    for name, code, kind, q, protected_weight in [
        ("Government-backed business or export loan", "export_credit", "sovereign", None, 0),
        ("Forfaiting of an avalised export bill", "forfaiting", "institution", 2, 0.30),
    ]:
        for amount in [360_000, 720_000]:
            draw = 900_000
            book = {
                "counterparties": [party("BORROWER", "FR"), party("PROVIDER", "GB", kind)],
                "loans": [loan("L", "BORROWER", draw, product_type=code)],
                "guarantees": [prior.guarantee("G", "PROVIDER", "L", amount)],
            }
            if q:
                book["ratings"] = [rating("PROVIDER", q)]
            rwa = draw - amount + amount * protected_weight
            yield (
                Product(name, "Structured contracts", "Guarantees; Trade", "193; 201; 213; 235"),
                Case(
                    name,
                    f"Enforceable cover on {amount / draw:.0%} of principal",
                    {"gross": draw, "effective_cover": amount, "provider_rw": protected_weight},
                    book,
                    draw,
                    rwa,
                    [
                        fact("0010", "0200", draw - amount, "0008"),
                        fact("0010", "0220", draw - amount, "0008"),
                    ],
                ),
            )


def sfts():
    from tests.fixtures.ccr.sft_fccm_review_builder import sft_collateral, sft_trade

    for name, lent, received, h_e, h_c in [
        ("Repo against cash", "corp_bond", "cash", 0.30, 0),
        ("Reverse repo secured by listed equity", "cash", "equity", 0, 0.30),
        ("Securities lending against securities", "corp_bond", "equity", 0.30, 0.30),
    ]:
        for collateral in [800_000.0, 1_050_000.0]:
            n = 1_000_000.0
            # Unrated corporate debt lent and non-main-index exchange-listed shares.
            t = sft_trade(
                "LEG",
                "NS",
                counterparty_reference="CP",
                notional=n,
                exposure_collateral_type=lent,
                exposure_security_residual_maturity_years=3.0,
            )
            pledge = sft_collateral("SEC", "NS", received, collateral)
            book = {"counterparties": [party("CP")], "sft_trades": [t], "sft_collateral": [pledge]}
            scale = math.sqrt(5 / 10)
            ead = max(0, n * (1 + h_e * scale) - collateral * (1 - h_c * scale))
            yield (
                Product(name, "Securities financing", "Markets", "223; 224; 226; 271"),
                Case(
                    name,
                    f"Collateral worth {collateral / n:.0%} of amount delivered",
                    {
                        "lent": lent,
                        "received": received,
                        "notional": n,
                        "collateral": collateral,
                        "ten_day_haircuts": [h_e, h_c],
                        "holding_days": 5,
                    },
                    book,
                    ead,
                    ead,
                    [fact("0090", "0200", ead), Cell("OF07.00.01.02", "0001", "0090", "0210", ead)],
                ),
            )


def fx_swaps():
    for near, far in [(800_000, 1_000_000), (1_100_000, 700_000)]:
        legs = []
        for ref, n, year, buy in [("NEAR", near, 2, True), ("FAR", far, 4, False)]:
            legs.append(
                {
                    "trade_id": ref,
                    "netting_set_id": "NS",
                    "transaction_type": "derivative",
                    "asset_class": "fx",
                    "currency": "GBP",
                    "notional": n,
                    "currency_leg2": "USD",
                    "notional_leg2": n / 0.8,
                    "start_date": AS_OF,
                    "maturity_date": AS_OF + timedelta(days=365 * year),
                    "is_long": buy,
                    "mtm_value": 0,
                }
            )
        ead = 0.04 * abs(near - far)
        book = {
            "counterparties": [party("CP") | {"counterparty_type": "non_financial"}],
            "trades": legs,
            "fx_rates": [{"currency_from": "USD", "currency_to": "GBP", "rate": 0.8}],
        }
        yield (
            Product("Forward-start FX swap", "Treasury hedging", "Markets", "274; 277a; 279b; 280"),
            Case(
                "Forward-start FX swap",
                "Net long near leg" if near > far else "Net short far leg",
                {"near": near, "far": far, "mtm": 0, "eligible_netting": True},
                book,
                ead,
                ead,
                [fact("0110", "0200", ead), Cell("OF07.00.01.02", "0001", "0110", "0211", ead)],
                expected_warnings=frozenset({"CCR030"}),
            ),
        )


def residuals():
    for years, value in [(1.0, 480_000.0), (1.6, 2_000_000.0), (5.0, 4_000_000.0)]:
        # Keep the original equal amounts; provide both inputs explicitly for #604.
        # The acceptance tests also prove the differing-valuation case.
        book = {
            "counterparties": [party("LEASE", kind="other_residual_lease")],
            "loans": [
                loan(
                    "RV",
                    "LEASE",
                    value,
                    product_type="lease_residual",
                    lease_residual_value=value,
                    lease_remaining_term_years=years,
                    maturity_date=AS_OF + timedelta(days=round(years * 365.25)),
                )
            ],
        }
        rwa = value / max(1, math.ceil(years - 0.5))
        yield (
            Product(
                "Operating lease or contract-hire residual",
                "Asset finance",
                "Asset finance",
                "134(7)",
            ),
            Case(
                "Operating lease or contract-hire residual",
                f"{years:g} years remaining",
                {"residual_value": value, "carrying_value": value, "lease_remaining_years": years},
                book,
                value,
                rwa,
                [fact("0070", "0220", rwa)],
            ),
        )


def agency_controls():
    """One shared no-exposure control and five economically distinct extensions."""
    name = "Agency and settlement services"
    for service, obligor, exposure, amount, ccf in [
        ("Agency only", "", "", 0, 0),
        ("Documentary collection with aval", "BILL", "AVAL", 420_000, 1),
        ("Merchant acquiring with funded chargeback", "MERCHANT", "loan", 155_000, 1),
        ("Payments with unsettled daylight overdraft", "PAYER", "loan", 730_000, 1),
        ("Custody with settlement advance", "CLIENT", "loan", 360_000, 1),
        (
            "Arranging mandate with binding revolving underwriting facility",
            "ISSUER",
            "underwriting",
            950_000,
            0.5,
        ),
        ("Insurance broking with a premium-finance loan", "INSURED", "loan", 205_000, 1),
    ]:
        control = 90_000.0
        book = {
            "counterparties": [party("CONTROL")],
            "loans": [loan("CONTROL", "CONTROL", control)],
        }
        if exposure:
            book["counterparties"].append(party(obligor))
            if exposure == "loan":
                book["loans"].append(loan("FUNDED", obligor, amount, product_type=service))
            else:
                book["contingents"] = [issued("OBLIGATION", obligor, amount, exposure)]
                if exposure == "underwriting":
                    book["contingents"][0].update(
                        obs_product=None, risk_type="MR", is_obs_commitment=True
                    )
        ead = control + amount * ccf
        yield (
            Product(
                name, "Service perimeter", "Accounts; Collections; Capital markets", "111; 122"
            ),
            Case(
                name,
                service,
                {
                    "unrelated_control": control,
                    "additional_obligation": exposure,
                    "nominal": amount,
                    "ccf": ccf,
                },
                book,
                ead,
                ead,
                [
                    fact("0070", "0200", control + (amount if exposure == "loan" else 0)),
                    fact(
                        "0080",
                        "0200",
                        amount * ccf if exposure not in ("", "loan") else 0,
                        sparse=True,
                    ),
                ],
            ),
        )
