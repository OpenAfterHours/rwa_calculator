"""Raw synthetic contracts and independently specified PRA001 reporting outcomes."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from tests.conformance.test_pra001_complex_receivables import _rwea as one_year_rwea
from tests.conformance.test_pra001_of08_rules import _corporate_risk_weight as five_year_rw

AS_OF = date(2027, 3, 31)
START = date(2025, 3, 31)
END = date(2033, 3, 31)
SA = "OF07.00.01.01"
IRB = "OF08.01.01.01"
OFF_IRB = "OF08.01.01.02"
GEO = "OF09.01.01.01"
CORP_RW = {1: 0.20, 2: 0.50, 3: 0.75, 4: 1.0, 5: 1.50, 6: 1.50, None: 1.0}
BANK_RW = {1: 0.20, 2: 0.30, 3: 0.50}
Row = dict[str, object]
Book = dict[str, list[Row]]


@dataclass(frozen=True)
class Cell:
    table: str
    member: str
    row: str
    column: str
    amount: float
    allow_absent_zero: bool = False


@dataclass(frozen=True)
class Case:
    family: str
    name: str
    terms: Row
    book: Book
    ead: float
    rwa: float
    extra: list[Cell]
    scheme: str = "SA"
    expected_warnings: frozenset[str] = field(default_factory=frozenset)

    def checks(self) -> list[Cell]:
        table = SA if self.scheme == "SA" else IRB
        member = {"SA": "0001", "F-IRB": "0012", "A-IRB": "0011"}[self.scheme]
        ead_col, rwa_col = ("0200", "0220") if self.scheme == "SA" else ("0110", "0260")
        return [
            Cell(table, member, "0010", ead_col, self.ead),
            Cell(table, member, "0010", rwa_col, self.rwa),
            *self.extra,
        ]


def party(ref, country="GB", kind="corporate", *, sme=False):
    return {
        "counterparty_reference": ref,
        "country_code": country,
        "entity_type": kind,
        "local_currency": "GBP",
        "annual_revenue": 2_000_000.0 if sme else 150_000_000.0,
        "is_managed_as_retail": sme,
        "default_status": False,
    }


def loan(ref, cp, amount, currency="GBP", **fields):
    return {
        "loan_reference": ref,
        "counterparty_reference": cp,
        "currency": currency,
        "product_type": "term_loan",
        "drawn_amount": float(amount),
        "seniority": "senior",
        "value_date": START,
        "maturity_date": END,
        "due_diligence_performed": True,
    } | fields


def line(ref, cp, limit, currency="GBP", **fields):
    return {
        "facility_reference": ref,
        "counterparty_reference": cp,
        "currency": currency,
        "product_type": "revolving_credit_facility",
        "limit": float(limit),
        "risk_type": "OC",
        "committed": True,
        "is_revolving": True,
        "value_date": START,
        "maturity_date": END,
        "due_diligence_performed": True,
    } | fields


def issued(ref, cp, nominal, product, **fields):
    return {
        "contingent_reference": ref,
        "counterparty_reference": cp,
        "currency": "GBP",
        "nominal_amount": float(nominal),
        "product_type": product.lower(),
        "obs_product": product,
        "value_date": START,
        "maturity_date": END,
        "due_diligence_performed": True,
    } | fields


def rating(cp, cqs):
    return {
        "rating_reference": "E-" + cp,
        "counterparty_reference": cp,
        "rating_type": "external",
        "rating_agency": "NOMINATED_ECAI",
        "rating_date": START,
        "cqs": cqs,
    }


def irating(cp, pd, model, grade=None):
    return {
        "rating_reference": "I-" + cp,
        "counterparty_reference": cp,
        "rating_type": "internal",
        "internal_rating_grade": grade or "G-" + cp,
        "model_id": model,
        "rating_date": START,
        "pd": pd,
    }


def permission(approach):
    return [{"model_id": approach, "exposure_class": "corporate", "approach": approach}]


def mapping(parent, child, kind):
    return {"parent_facility_reference": parent, "child_reference": child, "child_type": kind}


def guarantee(ref, provider, beneficiary, amount, **fields):
    return {
        "guarantee_reference": ref,
        "guarantor": provider,
        "currency": "GBP",
        "maturity_date": END,
        "original_maturity_years": 8.0,
        "amount_covered": float(amount),
        "beneficiary_type": "loan",
        "beneficiary_reference": beneficiary,
        "protection_type": "guarantee",
        "includes_restructuring": True,
        "is_unilaterally_cancellable": False,
        "is_unilaterally_changeable": False,
    } | fields


def provision(ref, kind, beneficiary, amount, stage=2):
    return {
        "provision_reference": ref,
        "beneficiary_type": kind,
        "beneficiary_reference": beneficiary,
        "provision_type": "scra",
        "ifrs9_stage": stage,
        "currency": "GBP",
        "as_of_date": START,
        "amount": float(amount),
    }


def cqs_breakdown(rwa, rated=True):
    return Cell(SA, "0008", "0010", "0230" if rated else "0235", rwa)


def off_balance():
    # Article 111 Table A1. The 100% category includes recourse factoring. On
    # commitments to issue another item, the lower applicable CCF governs.
    products = [
        ("bank acceptance", "ACCEPTANCE", None, False, None, 1.0),
        ("recourse factoring", "FACTORING_FACILITY", None, True, None, 1.0),
        ("credit substitute standby", "STANDBY_LC_CREDIT_SUBSTITUTE", None, False, None, 1.0),
        ("other issued item", "", "MR_ISSUED", False, None, 0.50),
        ("note issuance commitment", "", "MR", True, None, 0.50),
        ("ordinary commitment", "", "OC", True, None, 0.40),
        ("performance bond", "PERFORMANCE_BOND", None, False, None, 0.20),
        ("shipping guarantee", "SHIPPING_GUARANTEE", None, False, None, 0.20),
        ("unconditionally cancellable commitment", "", "LR", True, None, 0.10),
        ("commitment to issue non-credit-substitute LC", "", "OC", True, "MLR", 0.20),
    ]
    buckets = {1.0: "0190", 0.5: "0180", 0.4: "0171", 0.2: "0170", 0.1: "0160"}
    for i, (name, product, risk, commitment, underlying, ccf) in enumerate(products):
        q = (1, 2, 3, 4, 5, 6, None, 2, 3, 1)[i]
        drawn, nominal = 250_000.0, 900_000.0
        book = {
            "counterparties": [party("A")],
            "loans": [loan("L", "A", drawn)],
            "contingents": [
                issued(
                    "C",
                    "A",
                    nominal,
                    product or "commitment",
                    obs_product=product or None,
                    risk_type=risk,
                    is_obs_commitment=commitment,
                    underlying_risk_type=underlying,
                )
            ],
        }
        if q is not None:
            book["ratings"] = [rating("A", q)]
        ead = drawn + nominal * ccf
        yield Case(
            "Trade instruments and commitments",
            name,
            {"drawn": drawn, "nominal": nominal, "cqs": q, "ccf": ccf},
            book,
            ead,
            ead * CORP_RW[q],
            [
                Cell(SA, "0008", "0080", buckets[ccf], nominal),
                Cell(SA, "0008", "0080", "0200", nominal * ccf),
                Cell(SA, "0008", "0070", "0200", drawn),
                cqs_breakdown(ead * CORP_RW[q], q is not None),
            ],
        )


def cash_security():
    # Same-currency cash under the comprehensive method, no maturity haircut.
    terms = [
        ("unsecured", 0, 0),
        ("specific provision", 20_000, 0),
        ("quarter cash", 0, 250_000),
        ("cash and provision", 50_000, 250_000),
        ("half cash", 0, 500_000),
        ("near full cover", 0, 999_999),
        ("exactly covered", 0, 1_000_000),
        ("oversecured", 0, 1_200_000),
        ("cash covers net balance", 150_000, 850_000),
        ("cash exceeds balance after provision", 150_000, 950_000),
    ]
    for name, scra, cash in terms:
        nominal, drawn = 1_000_000.0, 100_000.0
        book = {
            "counterparties": [party("A")],
            "loans": [loan("L", "A", drawn)],
            "ratings": [rating("A", 3)],
            "contingents": [issued("C", "A", nominal, "PERFORMANCE_BOND")],
        }
        if scra:
            book["provisions"] = [provision("PV", "contingent", "C", scra)]
        if cash:
            book["collateral"] = [
                {
                    "collateral_reference": "CASH",
                    "collateral_type": "cash",
                    "currency": "GBP",
                    "market_value": float(cash),
                    "nominal_value": float(cash),
                    "beneficiary_type": "contingent",
                    "beneficiary_reference": "C",
                    "issuer_cqs": 1,
                    "issuer_type": "sovereign",
                    "residual_maturity_years": 6.0,
                    "original_maturity_years": 8.0,
                    "is_eligible_financial_collateral": True,
                    "valuation_date": START,
                    "valuation_type": "market",
                }
            ]
        off = 0.20 * max(0.0, nominal - scra - cash)
        yield Case(
            "Cash-secured performance bonds",
            name,
            {"drawn": drawn, "nominal": nominal, "provision": scra, "eligible_cash": cash},
            book,
            drawn + off,
            0.75 * (drawn + off),
            [
                Cell(SA, "0008", "0080", "0200", off, True),
                Cell(SA, "0008", "0070", "0220", drawn * 0.75),
            ],
        )


def lending_groups():
    # Group-partition labels describe independent approved legal snapshots.
    groups = [
        ("three independent borrowers", (400_000, 345_000, 220_000), "ABC"),
        ("first pair under common control", (400_000, 345_000, 220_000), "AAB"),
        ("all under common control", (400_000, 345_000, 220_000), "AAA"),
        ("connected group one penny below", (310_000, 320_000, 249_999.99), "AAA"),
        ("connected group at threshold", (310_000, 320_000, 250_000), "AAA"),
        ("connected group one penny above", (310_000, 320_000, 250_000.01), "AAA"),
        ("large borrower outside connected pair", (900_000, 320_000, 275_000), "ABB"),
        ("two corporate SMEs and one retail borrower", (550_000, 420_000, 275_000), "AAB"),
        ("third borrower joins larger connected group", (550_000, 420_000, 275_000), "AAA"),
        (
            "deconsolidated third borrower remains individually above threshold",
            (430_000, 450_000, 1_050_000),
            "AAB",
        ),
    ]
    for name, amounts, partition in groups:
        countries = ("GB", "FR", "DE")
        book = {
            "counterparties": [party(f"B{i}", c, sme=True) for i, c in enumerate(countries)]
            + [party("P" + p) for p in sorted(set(partition))],
            "loans": [loan(f"L{i}", f"B{i}", a) for i, a in enumerate(amounts)],
            "lending_mappings": [
                {"parent_counterparty_reference": "P" + p, "child_counterparty_reference": f"B{i}"}
                for i, p in enumerate(partition)
            ],
        }
        rwa = 0.0
        splits = {"0008": 0.0, "0009": 0.0}
        extra = []
        for i, (a, c) in enumerate(zip(amounts, countries, strict=True)):
            total = sum(v for p, v in zip(partition, amounts, strict=True) if p == partition[i])
            corporate = total > 880_000.0
            rw = 0.85 if corporate else 0.75
            rwa += a * rw
            splits["0008" if corporate else "0009"] += a
            extra.extend([Cell(GEO, c, "0170", "0075", a), Cell(GEO, c, "0170", "0090", a * rw)])
        extra.extend(
            Cell(SA, member, "0010", "0200", amount, True) for member, amount in splits.items()
        )
        if splits["0008"]:
            for member in ("0008", "0001"):
                extra.append(Cell(SA, member, "0010", "0235", splits["0008"] * 0.85))
        yield Case(
            "Connected SME groups",
            name,
            {"loans_GB_FR_DE": amounts, "group_partition": partition},
            book,
            sum(amounts),
            rwa,
            extra,
        )


def syndicated():
    variants = [
        ("minority participation", 0.10, 8e6, 3e6, 1e6, True),
        ("equal participation", 0.50, 8e6, 3e6, 1e6, True),
        ("amortised commitment", 0.20, 6e6, 3e6, 1e6, True),
        ("reduced legal availability", 0.30, 5e6, 3e6, 1e6, True),
        ("fully utilised line", 0.15, 4e6, 3e6, 1e6, True),
        ("predominantly documentary use", 0.40, 8e6, 1e6, 4e6, True),
        ("standalone LC alongside cash line", 0.25, 8e6, 3e6, 1e6, False),
        ("separate LC after legal cap reduction", 0.20, 5e6, 3e6, 1e6, False),
        ("concentrated cash draw", 0.35, 8e6, 7e6, 0.5e6, True),
        ("small LC on large undrawn ceiling", 0.125, 12e6, 2e6, 0.25e6, True),
    ]
    for name, share, limit, draw, lc, linked in variants:
        cap, cash, issued_lc = share * limit, share * draw, share * lc
        residual = cap - cash - (issued_lc if linked else 0)
        book = {
            "counterparties": [party("A")],
            "facilities": [line("LINE", "A", cap)],
            "loans": [loan("DRAW", "A", cash)],
            "contingents": [issued("LC", "A", issued_lc, "STANDBY_LC_NON_CREDIT_SUBSTITUTE")],
            "facility_mappings": [mapping("LINE", "DRAW", "loan")]
            + ([mapping("LINE", "LC", "contingent")] if linked else []),
        }
        off = residual * 0.4 + issued_lc * 0.2
        yield Case(
            "Syndicated borrowing-base revolvers",
            name,
            {
                "lender_share": share,
                "syndicate_limit": limit,
                "syndicate_draw": draw,
                "syndicate_lc": lc,
                "lc_inside": linked,
            },
            book,
            cash + off,
            cash + off,
            [
                Cell(SA, "0001", "0010", "0010", cap + (0 if linked else issued_lc)),
                Cell(SA, "0001", "0080", "0200", off),
                Cell(SA, "0001", "0080", "0171", residual, True),
            ],
        )


def portfolio_guarantees():
    # The contract shares its single maximum pro rata to covered claims. A claim
    # cannot exceed either the beneficiary balance or the undertaking.
    variants = [
        ("small shared cap", 100_000, 1, "live"),
        ("medium shared cap", 500_000, 2, "live"),
        ("large shared cap", 900_000, 3, "live"),
        ("signed on reporting date", 600_000, 2, "today"),
        ("signed after reporting date", 600_000, 2, "future"),
        ("cancellable undertaking", 600_000, 2, "cancellable"),
        ("retained first loss", 600_000, 2, "tranched"),
        ("first loss with small cap", 200_000, 1, "tranched"),
        ("stronger rated provider", 600_000, 1, "live"),
        ("weaker rated provider", 600_000, 3, "live"),
    ]
    for name, cap, q, state in variants:
        a, b = 750_000.0, 950_000.0
        recognized = cap if state in ("live", "today") else 0.0
        demand_a, demand_b = min(a, cap), min(b, cap)
        share_a = recognized * demand_a / (demand_a + demand_b)
        share_b = recognized - share_a
        covered = []
        for ref in ("LA", "LB"):
            covered.append(
                guarantee(
                    "COMMON",
                    "BANK",
                    ref,
                    cap,
                    protection_inception_date=AS_OF
                    + timedelta(days={"future": 1, "today": 0}.get(state, -365)),
                    is_unilaterally_cancellable=state == "cancellable",
                    attachment_amount=50_000.0 if state == "tranched" else None,
                )
            )
        book = {
            "counterparties": [
                party("A", "GB"),
                party("B", "FR"),
                party("BANK", "DE", "institution"),
            ],
            "loans": [loan("LA", "A", a), loan("LB", "B", b)],
            "ratings": [rating("BANK", q)],
            "guarantees": covered,
        }
        expected_warnings = (
            {"CRM027"}
            if state == "tranched"
            else ({"CRM012"} if state in {"future", "cancellable"} else set())
        )
        yield Case(
            "Capped multi-borrower guarantees",
            name,
            {
                "loans": [a, b],
                "common_cap": cap,
                "allocation": "pro rata to covered claims",
                "provider_cqs": q,
                "protection": state,
            },
            book,
            a + b,
            a + b - recognized * (1 - BANK_RW[q]),
            [
                Cell(SA, "0007", "0070", "0100", recognized, True),
                Cell(GEO, "GB", "0170", "0075", a - share_a),
                Cell(GEO, "FR", "0170", "0075", b - share_b),
                Cell(GEO, "DE", "0170", "0090", recognized * BANK_RW[q], True),
            ],
            expected_warnings=frozenset(expected_warnings),
        )


def overlapping():
    # Contract owners allocate the overlap to one provider before it enters the engine.
    variants = [
        ("narrow overlap to bank", 450_000, 250_000, 50_000, True, 2),
        ("narrow overlap to Crown", 450_000, 250_000, 50_000, False, 2),
        ("wide overlap to bank", 650_000, 550_000, 300_000, True, 3),
        ("wide overlap to Crown", 650_000, 550_000, 300_000, False, 3),
        ("fully overlapping bank claim prioritised", 350_000, 650_000, 350_000, True, 1),
        ("bank claim wholly displaced", 350_000, 650_000, 350_000, False, 1),
        ("fully overlapping Crown claim prioritised", 720_000, 250_000, 250_000, False, 2),
        ("Crown claim wholly displaced", 650_000, 250_000, 250_000, True, 2),
        ("disjoint full cover", 600_000, 400_000, 0, True, 3),
        ("disjoint partial cover", 300_000, 350_000, 0, False, 1),
    ]
    for name, bank, crown, overlap, bank_first, q in variants:
        b = bank - (0 if bank_first else overlap)
        c = crown - (overlap if bank_first else 0)
        residual = 1_000_000.0 - b - c
        book = {
            "counterparties": [
                party("A", "FR"),
                party("BANK", "DE", "institution"),
                party("CROWN", "GB", "sovereign"),
            ],
            "loans": [loan("L", "A", 1e6)],
            "ratings": [rating("BANK", q)],
            "guarantees": [
                guarantee("G-" + p, p, "L", v) for p, v in (("BANK", b), ("CROWN", c)) if v
            ],
        }
        yield Case(
            "Overlapping bank and sovereign guarantees",
            name,
            {
                "bank_claim": bank,
                "crown_claim": crown,
                "overlap": overlap,
                "priority": "bank" if bank_first else "Crown",
                "provider_cqs": q,
            },
            book,
            1e6,
            residual + b * BANK_RW[q],
            [
                Cell(SA, "0001", "0010", "0230", b * BANK_RW[q], True),
                Cell(SA, "0001", "0010", "0235", residual, True),
                Cell(SA, "0007", "0010", "0230", b * BANK_RW[q], True),
                Cell(SA, "0008", "0010", "0235", residual, True),
                Cell(SA, "0008", "0070", "0090", -(b + c)),
                Cell(SA, "0007", "0070", "0100", b, True),
                Cell(SA, "0002", "0070", "0100", c, True),
                Cell(GEO, "FR", "0170", "0075", residual, True),
                Cell(GEO, "DE", "0170", "0090", b * BANK_RW[q], True),
            ],
        )


def advanced_facilities():
    variants = [
        ("sterling floor below estimate", "GBP", 1.0, 1e6, 0.70, 810_000),
        ("sterling floor above estimate", "GBP", 1.0, 1e6, 0.70, 710_000),
        ("estimate exactly at sterling floor", "GBP", 1.0, 1e6, 0.50, 600_000),
        ("one currency unit below euro floor", "EUR", 0.84, 2e6, 0.50, 1_199_999),
        ("one currency unit above euro floor", "EUR", 0.84, 2e6, 0.50, 1_200_001),
        ("high utilisation under weak euro", "EUR", 0.72, 2e6, 0.95, 1_980_000),
        ("low utilisation under strong euro", "EUR", 1.13, 2e6, 0.05, 350_000),
        ("fully drawn euro line above model", "EUR", 0.88, 1.5e6, 1.0, 1_400_000),
        ("fully drawn euro line above carrying amount", "EUR", 0.88, 1.5e6, 1.0, 1_800_000),
        ("fully drawn sterling line above carrying amount", "GBP", 1.0, 2.4e6, 1.0, 2_575_000),
    ]
    model = "advanced_irb"
    pd = 0.018
    lgd = 0.30
    for name, ccy, fx, limit, util, estimate in variants:
        draw = limit * util
        fields = {"lgd": lgd, "has_sufficient_collateral_data": True}
        book = {
            "counterparties": [party("A")],
            "facilities": [line("R", "A", limit, ccy, ead_modelled=float(estimate), **fields)],
            "loans": [
                loan("D", "A", draw, ccy, product_type="revolving_credit_facility", **fields)
            ],
            "facility_mappings": [mapping("R", "D", "loan")],
            "ratings": [irating("A", pd, model)],
            "model_permissions": permission(model),
        }
        if ccy != "GBP":
            book["fx_rates"] = [{"currency_from": ccy, "currency_to": "GBP", "rate": fx}]
        ead = max(estimate, draw + 0.5 * 0.4 * (limit - draw)) * fx
        off = ead - draw * fx if draw < limit else 0.0
        yield Case(
            "Advanced IRB facility estimates",
            name,
            {
                "currency": ccy,
                "gbp_per_unit": fx,
                "limit": limit,
                "draw": draw,
                "model_estimate": estimate,
            },
            book,
            ead,
            ead * five_year_rw(pd, lgd),
            [
                Cell(OFF_IRB, "0011", "0010", "0120", off, True),
                Cell(IRB, "0011", "0010", "0282", ead * pd * lgd),
                Cell("OF09.02.01.01", "GB", "0055", "0105", ead),
            ],
            "A-IRB",
        )


def receivables():
    # Three distinct accounting legs. Credit and the ordinary loan share a grade.
    variants = [
        ("low dilution incidence", 750_000, 80_000, 210_000, 0.010, 0.002),
        ("high dilution incidence", 750_000, 80_000, 210_000, 0.010, 0.080),
        ("low debtor PD", 750_000, 80_000, 210_000, 0.002, 0.020),
        ("high debtor PD", 750_000, 80_000, 210_000, 0.045, 0.020),
        ("large dilution leg", 500_000, 275_000, 210_000, 0.012, 0.030),
        ("small dilution leg", 500_000, 15_000, 210_000, 0.012, 0.030),
        ("ordinary-loan dominated", 350_000, 35_000, 1_400_000, 0.018, 0.015),
        ("purchased-credit dominated", 1_400_000, 35_000, 350_000, 0.018, 0.015),
        ("matched debtor and dilution probabilities", 650_000, 125_000, 400_000, 0.025, 0.025),
        ("dilution risk above debtor probability", 650_000, 125_000, 400_000, 0.005, 0.050),
    ]
    model = "foundation_irb"
    for name, credit, dilution, ordinary, pd, dilution_el in variants:
        one_year = date(2028, 3, 30)
        book = {
            "counterparties": [party(cp) for cp in ("BUY", "DIL", "ORD")],
            "loans": [
                loan(
                    "P",
                    "BUY",
                    credit,
                    maturity_date=one_year,
                    purchased_receivables_subtype="senior",
                ),
                loan(
                    "D",
                    "DIL",
                    dilution,
                    maturity_date=one_year,
                    purchased_receivables_subtype="dilution_risk",
                    el_dilution_estimate=dilution_el,
                ),
                loan("O", "ORD", ordinary, maturity_date=one_year),
            ],
            "ratings": [
                irating("BUY", pd, model, "G1"),
                irating("DIL", None, model, "DILUTION"),
                irating("ORD", pd, model, "G1"),
            ],
            "model_permissions": permission(model),
        }
        dil_rwa = one_year_rwea(dilution, dilution_el, 1.0)
        credit_rwa = one_year_rwea(credit, pd, 0.4)
        grade_rwa = one_year_rwea(credit + ordinary, pd, 0.4)
        geography = [
            Cell("OF09.02.01.01", "x1", row, col, amount)
            for row, balance, risk in (
                ("0030", credit + dilution + ordinary, grade_rwa + dil_rwa),
                ("0049", credit + dilution, credit_rwa + dil_rwa),
                ("0055", ordinary, one_year_rwea(ordinary, pd, 0.4)),
            )
            for col, amount in (("0010", balance), ("0105", balance), ("0110", risk))
        ]
        yield Case(
            "Purchased receivables and dilution",
            name,
            {
                "purchased_credit": credit,
                "dilution": dilution,
                "ordinary": ordinary,
                "debtor_pd": pd,
                "dilution_el": dilution_el,
            },
            book,
            credit + dilution + ordinary,
            grade_rwa + dil_rwa,
            [
                Cell(IRB, "0012", "0175", "0260", credit_rwa),
                Cell(IRB, "0012", "0180", "0260", dil_rwa),
                Cell(IRB, "0012", "0070", "0260", grade_rwa),
                Cell(
                    IRB,
                    "0012",
                    "0010",
                    "0280",
                    (credit + ordinary) * pd * 0.4 + dilution * dilution_el,
                ),
                *geography,
            ],
            "F-IRB",
        )


def institutions():
    origin = date(2027, 3, 1)
    variants = [
        ("rated advance at three calendar months", 4, None, date(2027, 6, 1), False, False, 0.50),
        ("rated advance after three calendar months", 4, None, date(2027, 6, 2), False, False, 1.0),
        ("rated goods LC at six calendar months", 4, None, date(2027, 9, 1), True, True, 0.50),
        ("rated goods LC after six calendar months", 4, None, date(2027, 9, 2), True, True, 1.0),
        (
            "enhanced A goods LC within six months",
            None,
            "A_ENHANCED",
            date(2027, 8, 1),
            True,
            True,
            0.20,
        ),
        (
            "enhanced A LC without goods attestation",
            None,
            "A_ENHANCED",
            date(2027, 8, 1),
            True,
            False,
            0.30,
        ),
        ("grade B short advance", None, "B", date(2027, 5, 20), False, False, 0.50),
        ("grade B long advance", None, "B", date(2028, 5, 20), False, False, 0.75),
        ("grade C short advance", None, "C", date(2027, 5, 20), False, False, 1.5),
        ("ordinary grade A long goods LC", None, "A", date(2027, 12, 1), True, True, 0.40),
    ]
    for name, q, grade, maturity, is_lc, goods, rw in variants:
        nominal = 750_000.0
        cp = party("B", "GB", "institution") | {"scra_grade": grade}
        book = {"counterparties": [cp]}
        if q:
            book["ratings"] = [rating("B", q)]
        if is_lc:
            book["contingents"] = [
                issued(
                    "LC",
                    "B",
                    nominal,
                    "DOCUMENTARY_CREDIT",
                    value_date=origin,
                    maturity_date=maturity,
                    is_short_term_trade_lc=goods,
                )
            ]
        else:
            book["loans"] = [loan("L", "B", nominal, value_date=origin, maturity_date=maturity)]
        ead = nominal * (0.2 if is_lc else 1.0)
        row = "0080" if is_lc else "0070"
        yield Case(
            "Interbank lending and documentary credits",
            name,
            {
                "nominal": nominal,
                "start": origin,
                "maturity": maturity,
                "cqs": q,
                "scra_grade": grade,
                "documentary_lc": is_lc,
                "goods_attested": goods,
            },
            book,
            ead,
            ead * rw,
            [Cell(SA, "0007", row, "0200", ead), Cell(SA, "0007", row, "0220", ead * rw)],
        )


def shared_facilities():
    profiles = [
        ("weak euro, linked LC", 0.65, True, 750_000, 650_000),
        ("strong euro, linked LC", 1.05, True, 750_000, 650_000),
        ("standalone LC with tight cash sublimit", 0.90, False, 525_000, 700_000),
        ("linked LC with tight cash sublimit", 0.90, True, 525_000, 700_000),
        ("standalone LC, cash sublimit uses shared headroom", 1.10, False, 800_000, 800_000),
    ]
    for irb in (False, True):
        for name, fx, linked, cash_limit, issue_limit in profiles:
            limit = 1_000_000.0
            eur_draw = 310_000.0
            gbp_draw = 190_000.0
            eur_lc = 150_000.0
            lc = eur_lc * fx
            draw_a = eur_draw * fx
            used_lc = lc if linked else 0.0
            root_left = limit - draw_a - gbp_draw - used_lc
            cash_left = min(cash_limit * fx - draw_a, root_left)
            issue_left = min(issue_limit - gbp_draw - used_lc, root_left - cash_left)
            # Lender-approved sequence uses cash sublimit first. The contract
            # has no unassigned umbrella capacity in these five profiles.
            unallocated = root_left - cash_left - issue_left
            if unallocated > 1e-7:
                raise ValueError("Choose sublimits that cover all remaining umbrella commitment")
            model = "foundation_irb"
            pd_a, pd_b = 0.015, 0.020
            book = {
                "counterparties": [party("A", "GB"), party("B", "FR")],
                "loans": [loan("LA", "A", eur_draw, "EUR"), loan("LB", "B", gbp_draw)],
                "facilities": [
                    line("R", "A", limit),
                    line("CA", "A", cash_limit, "EUR"),
                    line("IB", "B", issue_limit, underlying_risk_type="MLR"),
                ],
                "contingents": [
                    issued(
                        "LC",
                        "B",
                        eur_lc,
                        "STANDBY_LC_NON_CREDIT_SUBSTITUTE",
                        currency="EUR",
                        bs_type="OFB",
                        is_obs_commitment=False,
                    )
                ],
                "facility_mappings": [
                    mapping("R", "CA", "facility"),
                    mapping("R", "IB", "facility"),
                    mapping("CA", "LA", "loan"),
                    mapping("IB", "LB", "loan"),
                ]
                + ([mapping("IB", "LC", "contingent")] if linked else []),
                "fx_rates": [{"currency_from": "EUR", "currency_to": "GBP", "rate": fx}],
            }
            if irb:
                book["ratings"] = [irating("A", pd_a, model), irating("B", pd_b, model)]
                book["model_permissions"] = permission(model)
            else:
                book["ratings"] = [rating("A", 3), rating("B", 3)]
            a = draw_a + cash_left * 0.4
            b = gbp_draw + (lc + issue_left) * 0.2
            rwa_a = a * (five_year_rw(pd_a, 0.4) if irb else 0.75)
            rwa_b = b * (five_year_rw(pd_b, 0.4) if irb else 0.75)
            if irb:
                extra = [
                    Cell("OF09.02.01.01", c, "0055", col, val)
                    for c, vals in (("GB", (a, rwa_a)), ("FR", (b, rwa_b)))
                    for col, val in zip(("0105", "0110"), vals, strict=True)
                ]
            else:
                extra = [
                    Cell(GEO, c, "0070", col, val)
                    for c, vals in (("GB", (a, rwa_a)), ("FR", (b, rwa_b)))
                    for col, val in zip(("0075", "0090"), vals, strict=True)
                ]
            scheme = "F-IRB" if irb else "SA"
            yield Case(
                "Shared multicurrency facilities",
                scheme + " " + name,
                {
                    "umbrella": limit,
                    "eur_cash_limit": cash_limit,
                    "gbp_issuance_limit": issue_limit,
                    "eur_draw": eur_draw,
                    "gbp_draw": gbp_draw,
                    "eur_lc": eur_lc,
                    "gbp_per_eur": fx,
                    "linked_lc": linked,
                },
                book,
                a + b,
                rwa_a + rwa_b,
                extra,
                scheme,
            )


FAMILIES = (
    off_balance,
    cash_security,
    lending_groups,
    syndicated,
    portfolio_guarantees,
    overlapping,
    advanced_facilities,
    receivables,
    institutions,
    shared_facilities,
)
