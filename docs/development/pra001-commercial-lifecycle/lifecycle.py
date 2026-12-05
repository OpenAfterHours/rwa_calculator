"""Contract snapshots and independent GBP expectations for the PRA001 lifecycle review."""

from __future__ import annotations

import math
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pra001-100-scenarios"))
from scenarios import (
    AS_OF,
    BANK_RW,
    CORP_RW,
    GEO,
    IRB,
    OFF_IRB,
    SA,
    Case,
    Cell,
    five_year_rw,
    guarantee,
    irating,
    issued,
    line,
    loan,
    mapping,
    party,
    permission,
    provision,
    rating,
)


def sa(row, column, amount, member="0001"):
    return Cell(SA, member, row, column, amount, allow_absent_zero=amount == 0)


def geo(country, row, ead, rwa):
    return [Cell(GEO, country, row, "0075", ead), Cell(GEO, country, row, "0090", rwa)]


def syndicated_amendments():
    """The bank books only its retained share of each legal obligation."""
    phases = [
        ("Signing", 5_000_000, 700_000, 450_000, 250_000),
        ("Seasonal draw", 5_000_000, 2_500_000, 800_000, 250_000),
        ("Principal repayment", 5_000_000, 900_000, 800_000, 250_000),
        ("Legal ceiling reduced", 3_000_000, 900_000, 800_000, 250_000),
        ("Ceiling fully utilised", 3_000_000, 1_950_000, 800_000, 250_000),
    ]
    for share, q in [(0.15, 2), (0.55, None)]:
        for phase, cap, draw, credit, bond in phases:
            headroom = (cap - draw - credit - bond) * share
            funded = draw * share
            off = headroom * 0.4 + credit * share + bond * share * 0.2
            book = {
                "counterparties": [party("EXPORTER")],
                "facilities": [line("UMBRELLA", "EXPORTER", share * cap)],
                "loans": [loan("R", "EXPORTER", funded)],
                "contingents": [
                    issued("FIN", "EXPORTER", credit * share, "FINANCIAL_GUARANTEE"),
                    issued("PERF", "EXPORTER", bond * share, "PERFORMANCE_BOND"),
                ],
                "facility_mappings": [
                    mapping("UMBRELLA", r, k)
                    for r, k in [("R", "loan"), ("FIN", "contingent"), ("PERF", "contingent")]
                ],
            }
            if q:
                book["ratings"] = [rating("EXPORTER", q)]
            ead = funded + off
            yield Case(
                "Syndicated multi-product revolver",
                f"{phase}, {share:.0%} participation",
                {
                    "contract_limit": cap,
                    "cash_draw": draw,
                    "financial_guarantee": credit,
                    "performance_bond": bond,
                    "share": share,
                    "cqs": q,
                },
                book,
                ead,
                ead * CORP_RW[q],
                [
                    sa("0070", "0200", funded),
                    sa("0080", "0200", off),
                    sa("0080", "0190", credit * share),
                    sa("0080", "0170", bond * share),
                    sa("0080", "0171", headroom),
                ],
            )


def crystallisation():
    for code, ccf in [("FINANCIAL_GUARANTEE", 1.0), ("SHIPPING_GUARANTEE", 0.2)]:
        for state, claimed, repaid, scra in [
            ("Outstanding", 0, 0, 0),
            ("Claim provision", 0, 0, 120_000),
            ("Partial payment to beneficiary", 360_000, 0, 0),
            ("Payment and partial recovery", 360_000, 145_000, 0),
            ("Fully called; recovery outstanding", 1_200_000, 185_000, 0),
        ]:
            ceiling = 1_200_000
            funded = claimed - repaid
            residual = ceiling - claimed
            book = {
                "counterparties": [party("APPLICANT")],
                "ratings": [rating("APPLICANT", 3)],
                "loans": [loan("BASE", "APPLICANT", 55_000)],
            }
            if funded:
                book["loans"].append(
                    loan("REIMBURSE", "APPLICANT", funded, product_type="reimbursement_claim")
                )
            if residual:
                book["contingents"] = [issued("UNDERTAKING", "APPLICANT", residual, code)]
            if scra:
                book["provisions"] = [provision("P", "contingent", "UNDERTAKING", scra)]
            # Keep the original instrument on the reimbursement booking even once it is fully called.
            if funded:
                book["loans"][-1]["product_type"] = f"{code.lower()}_reimbursement"
            off = (residual - scra) * ccf
            draw = 55_000 + funded
            yield Case(
                "Issued guarantee crystallisation",
                f"{code} — {state}",
                {
                    "initial_limit": ceiling,
                    "claimed": claimed,
                    "repaid": repaid,
                    "scra_on_uncalled": scra,
                    "ccf": ccf,
                },
                book,
                draw + off,
                (draw + off) * 0.75,
                [
                    sa("0070", "0200", draw, "0008"),
                    sa("0080", "0200", off, "0008"),
                    sa("0080", "0190" if ccf == 1 else "0170", residual - scra, "0008"),
                ],
            )


def effective_cover():
    for amount, q in [(320_000, 1), (760_000, 3)]:
        for label, inception, cancellable, novated in [
            ("Starts tomorrow", 1, False, False),
            ("Starts today", 0, False, False),
            ("Already effective", -365, False, False),
            ("Cancellable undertaking", -365, True, False),
            ("Replaced by stronger obligor", -365, False, True),
        ]:
            gross = 1_350_000
            debtor_q = 1 if novated else None
            bank_rw = BANK_RW[q]
            debtor_rw = CORP_RW[debtor_q]
            eligible = inception <= 0 and not cancellable
            recognised = amount if eligible and bank_rw < debtor_rw else 0
            book = {
                "counterparties": [party("TRADER"), party("BANK", "DE", "institution")],
                "loans": [loan("RECEIVABLE", "TRADER", gross)],
                "ratings": [rating("BANK", q)],
                "guarantees": [
                    guarantee(
                        "PAYMENT",
                        "BANK",
                        "RECEIVABLE",
                        amount,
                        protection_inception_date=AS_OF + timedelta(days=inception),
                        is_unilaterally_cancellable=cancellable,
                    )
                ],
            }
            if debtor_q:
                book["ratings"].append(rating("TRADER", debtor_q))
            rwa = (gross - recognised) * debtor_rw + recognised * bank_rw
            yield Case(
                "Received export-credit protection",
                f"{label}, bank CQS {q}",
                {
                    "principal": gross,
                    "cover": amount,
                    "provider_cqs": q,
                    "borrower_cqs": debtor_q,
                    "inception_offset_days": inception,
                    "cancellable": cancellable,
                },
                book,
                gross,
                rwa,
                [
                    sa("0010", "0200", gross - recognised, "0008"),
                    sa("0010", "0200", recognised, "0007"),
                    sa("0010", "0220", recognised * bank_rw, "0007"),
                ],
                expected_warnings=frozenset() if eligible else frozenset({"CRM012"}),
            )


def connected_smes():
    for linked in [False, True]:
        for label, b in [
            ("Before expansion", 280_000),
            ("One pound below", 359_999),
            ("At ceiling", 360_000),
            ("One pound above", 360_001),
            ("Large second draw", 630_000),
        ]:
            a = 520_000
            book = {
                "counterparties": [
                    party("MFG", "GB", sme=True),
                    party("SALES", "FR", sme=True),
                    party("HOLD"),
                ],
                "loans": [
                    loan("PLANT", "MFG", a, product_type="equipment_loan"),
                    loan("STOCK", "SALES", b, product_type="inventory_loan"),
                ],
                "lending_mappings": [
                    {"parent_counterparty_reference": "HOLD", "child_counterparty_reference": cp}
                    for cp in (["MFG", "SALES"] if linked else ["MFG"])
                ],
            }
            corp = linked and a + b > 880_000
            rw = 0.85 if corp else 0.75
            yield Case(
                "Connected SME acquisition",
                f"{label}, {'common parent' if linked else 'independent borrowers'}",
                {"plant": a, "inventory": b, "common_control": linked, "group_limit": 880_000},
                book,
                a + b,
                (a + b) * rw,
                [
                    sa("0010", "0200", a + b if corp else 0, "0008"),
                    sa("0010", "0200", 0 if corp else a + b, "0009"),
                    *geo("GB", "0170", a, a * rw),
                    *geo("FR", "0170", b, b * rw),
                ],
            )


def default_and_provision():
    for default in [False, True]:
        for label, scra in [
            ("Zero allowance", 0),
            ("Below 20%", 199_999),
            ("Exactly 20%", 200_000),
            ("Above 20%", 200_001),
            ("Deep impairment", 720_000),
        ]:
            gross = 1_000_000
            net = gross - scra
            control = 145_000
            book = {
                "counterparties": [party("DEBTOR") | {"default_status": default}, party("CONTROL")],
                "loans": [
                    loan("TERM", "DEBTOR", gross, is_defaulted=default),
                    loan("CONTROL", "CONTROL", control),
                ],
                "ratings": [rating("CONTROL", 2)],
            }
            if scra:
                book["provisions"] = [
                    provision("SPECIFIC", "loan", "TERM", scra, stage=3 if default else 2)
                ]
            rw = 1.5 if default and scra < 0.2 * gross else 1.0
            yield Case(
                "Default and specific impairment",
                f"{'Defaulted' if default else 'Performing'} — {label}",
                {
                    "amount_outstanding": gross,
                    "scra": scra,
                    "defaulted": default,
                    "rated_control": control,
                },
                book,
                control + net,
                control * 0.5 + net * rw,
                [
                    sa("0010", "0200", net if default else 0, "0011"),
                    sa("0010", "0220", net * rw if default else 0, "0011"),
                    sa("0070", "0220", control * 0.5 + (0 if default else net), "0008"),
                ],
            )


def property_revaluation():
    value = 2_000_000
    trade = 240_000
    for kind, levels in [
        ("residential", [(0.5, 0.30), (0.50005, 0.35), (0.8, 0.5), (0.80005, 0.6), (1.05, 1.05)]),
        ("commercial", [(0.55, 1.0), (0.79995, 1.0), (0.8, 1.0), (0.80005, 1.1), (1.05, 1.1)]),
    ]:
        for ltv, rw in levels:
            draw = round(value * ltv)
            book = {
                "counterparties": [
                    party("LANDLORD") | {"borrower_income_currency": "GBP"},
                    party("TENANT"),
                ],
                "loans": [
                    loan("MORT", "LANDLORD", draw, product_type="mortgage", has_income_cover=True)
                ],
                "contingents": [issued("BOND", "TENANT", trade, "PERFORMANCE_BOND")],
                "ratings": [rating("TENANT", 3)],
                "collateral": [
                    {
                        "collateral_reference": "PROP",
                        "collateral_type": "real_estate",
                        "currency": "GBP",
                        "market_value": value,
                        "nominal_value": value,
                        "valuation_type": "market",
                        "valuation_date": AS_OF,
                        "beneficiary_type": "loan",
                        "beneficiary_reference": "MORT",
                        "property_type": kind,
                        "property_ltv": ltv,
                        "is_qualifying_re": True,
                        "is_income_producing": True,
                        "is_eligible_irb_collateral": True,
                    }
                ],
            }
            off = trade * 0.2
            yield Case(
                "Income-property mortgage and tenant bond",
                f"{kind}, {ltv:.3%} LTV",
                {
                    "valuation": value,
                    "mortgage": draw,
                    "ltv": ltv,
                    "weight": rw,
                    "separate_tenant_bond": trade,
                },
                book,
                draw + off,
                draw * rw + off * 0.75,
                [
                    sa("0070", "0220", draw * rw),
                    sa("0070", "0200", draw),
                    sa("0080", "0200", off, "0008"),
                ],
            )


def shared_cross_border():
    model = "foundation_irb"
    for irb in [False, True]:
        for label, fx, cap, cash_limit, lc, linked in [
            ("Cash sublimit governs", 0.85, 1_150_000, 720_000, 110_000, True),
            ("Tighter umbrella", 0.85, 850_000, 800_000, 110_000, True),
            ("LC becomes standalone", 0.85, 850_000, 800_000, 110_000, False),
            ("Euro appreciation", 1.02, 850_000, 800_000, 110_000, True),
            ("Letter of credit partially expires", 1.02, 850_000, 800_000, 30_000, True),
        ]:
            loan_a = 280_000
            loan_b = 170_000
            limit_b = 950_000
            book = {
                "counterparties": [party("EU", "FR"), party("UK", "GB")],
                "loans": [loan("DRAW-EU", "EU", loan_a, "EUR"), loan("DRAW-UK", "UK", loan_b)],
                "facilities": [
                    line("SHARED", "EU", cap),
                    line("CASH", "EU", cash_limit, "EUR"),
                    line("ISSUE", "UK", limit_b, underlying_risk_type="MLR"),
                ],
                "contingents": [
                    issued(
                        "LC", "UK", lc, "DOCUMENTARY_CREDIT", bs_type="OFB", is_obs_commitment=False
                    )
                ],
                "facility_mappings": [
                    mapping("SHARED", "CASH", "facility"),
                    mapping("SHARED", "ISSUE", "facility"),
                    mapping("CASH", "DRAW-EU", "loan"),
                    mapping("ISSUE", "DRAW-UK", "loan"),
                ],
                "fx_rates": [{"currency_from": "EUR", "currency_to": "GBP", "rate": fx}],
            }
            if linked:
                book["facility_mappings"].append(mapping("ISSUE", "LC", "contingent"))
            head = cap - loan_a * fx - loan_b - (lc if linked else 0)
            avail_a = min(head, (cash_limit - loan_a) * fx)
            avail_b = min(head - avail_a, limit_b - loan_b - (lc if linked else 0))
            assert abs(head - avail_a - avail_b) < 1e-8
            a = loan_a * fx + 0.4 * avail_a
            b = loan_b + 0.2 * (lc + avail_b)
            if irb:
                book["ratings"] = [irating("EU", 0.012, model), irating("UK", 0.024, model)]
                book["model_permissions"] = permission(model)
                ra = a * five_year_rw(0.012, 0.4)
                rb = b * five_year_rw(0.024, 0.4)
                extras = [
                    Cell("OF09.02.01.01", ctry, "0055", col, val)
                    for ctry, ev, rv in [("FR", a, ra), ("GB", b, rb)]
                    for col, val in [("0105", ev), ("0110", rv)]
                ]
                extras.extend(
                    [
                        Cell(IRB, "0012", "0017", "0020", avail_a),
                        Cell(IRB, "0012", "0017", "0110", 0.4 * avail_a),
                    ]
                )
            else:
                book["ratings"] = [rating("EU", 2), rating("UK", 3)]
                ra = a * 0.5
                rb = b * 0.75
                extras = [*geo("FR", "0070", a, ra), *geo("GB", "0070", b, rb)]
            scheme = "F-IRB" if irb else "SA"
            yield Case(
                "Shared euro cash and sterling issuance",
                f"{scheme} — {label}",
                {
                    "umbrella": cap,
                    "euro_cash_sublimit": cash_limit,
                    "sterling_issuance_limit": limit_b,
                    "fx": fx,
                    "eur_draw": loan_a,
                    "gbp_draw": loan_b,
                    "gbp_lc": lc,
                    "lc_inside_cap": linked,
                    "cash_has_priority": True,
                },
                book,
                a + b,
                ra + rb,
                extras,
                scheme,
            )


def airb_floor():
    model = "advanced_irb"
    pd = 0.013
    lgd = 0.32
    for ccy, fx in [("EUR", 0.82), ("USD", 0.73)]:
        for label, draw, diff in [
            ("Estimate below floor", 180_000, -30_000),
            ("One unit below", 410_000, -1),
            ("At floor", 410_000, 0),
            ("One unit above", 410_000, 1),
            ("Near exhaustion", 999_000, 27_000),
        ]:
            limit = 1_000_000
            floor = draw + 0.5 * 0.4 * (limit - draw)
            estimate = floor + diff
            fields = {"lgd": lgd, "has_sufficient_collateral_data": True}
            book = {
                "counterparties": [party("BORR")],
                "facilities": [line("REV", "BORR", limit, ccy, ead_modelled=estimate, **fields)],
                "loans": [
                    loan(
                        "USE", "BORR", draw, ccy, product_type="revolving_credit_facility", **fields
                    )
                ],
                "facility_mappings": [mapping("REV", "USE", "loan")],
                "ratings": [irating("BORR", pd, model)],
                "model_permissions": permission(model),
                "fx_rates": [{"currency_from": ccy, "currency_to": "GBP", "rate": fx}],
            }
            ead = max(estimate, floor) * fx
            yield Case(
                "A-IRB model estimate meets the floor",
                f"{ccy} — {label}",
                {
                    "currency": ccy,
                    "fx": fx,
                    "committed": limit,
                    "drawn": draw,
                    "estimate": estimate,
                    "statutory_floor_local": floor,
                    "pd": pd,
                    "lgd": lgd,
                },
                book,
                ead,
                ead * five_year_rw(pd, lgd),
                [
                    Cell(OFF_IRB, "0011", "0010", "0120", ead - draw * fx),
                    Cell(IRB, "0011", "0017", "0020", (limit - draw) * fx),
                    Cell(IRB, "0011", "0017", "0110", ead - draw * fx),
                    Cell(IRB, "0011", "0010", "0282", ead * pd * lgd),
                    Cell("OF09.02.01.01", "GB", "0055", "0105", ead),
                ],
                "A-IRB",
            )


def pool_and_cards():
    draw_a, draw_b, card = 600_000, 400_000, 350_000
    for shared in [False, True]:
        for label, deposit in [
            ("Small surplus", 90_000),
            ("Matches one balance", 400_000),
            ("Below combined draws", 990_000),
            ("Exactly matches both draws", 1_000_000),
            ("Exceeds both draws", 1_300_000),
        ]:
            book = {
                "counterparties": [party("A"), party("B"), party("DEP"), party("CARD")],
                "ratings": [rating("A", 2), rating("B", 3)],
                "loans": [
                    loan("A-TERM", "A", draw_a, netting_agreement_reference="POOL"),
                    loan("B-TERM", "B", draw_b, netting_agreement_reference="POOL"),
                    loan(
                        "DEP",
                        "DEP",
                        -deposit,
                        netting_agreement_reference="POOL" if shared else "SOLO",
                    ),
                ],
                "facilities": [line("CARD", "CARD", card, product_type="charge_card")],
            }
            adj = min(draw_a + draw_b, deposit) if shared else 0
            remain = 1 - adj / (draw_a + draw_b)
            rwa = (draw_a * 0.5 + draw_b * 0.75) * remain + card * 0.4
            yield Case(
                "Multi-entity cash pool and separate charge card",
                f"{label}, {'eligible pool' if shared else 'separate deposit'}",
                {
                    "loan_a": draw_a,
                    "loan_b": draw_b,
                    "deposit": deposit,
                    "separate_card_limit": card,
                    "enforceable_cross_entity_pool": shared,
                },
                book,
                (draw_a + draw_b) * remain + card * 0.4,
                rwa,
                [
                    sa("0070", "0035", -adj),
                    sa("0070", "0200", (draw_a + draw_b) * remain),
                    sa("0080", "0200", card * 0.4),
                ],
                expected_warnings=frozenset({"CRM016"}) if shared else frozenset(),
            )


def derivatives():
    def ead(v, addon):
        if not addon:
            return max(v, 0.0)
        mult = min(1.0, 0.05 + 0.95 * math.exp(min(v, 0.0) / (1.9 * addon)))
        return max(v, 0.0) + mult * addon

    for separate in [False, True]:
        for label, qty, v1, v2 in [
            ("Directional hedge", 250_000, 30_000, -5_000),
            ("Near match", 990_000, 50_000, -49_000),
            ("Matched principals", 1_000_000, 75_000, -30_000),
            ("Overhedge", 1_350_000, -22_000, 5_000),
            ("Underwater net position", 720_000, -86_000, 6_000),
        ]:
            book = {
                "counterparties": [party("CP") | {"counterparty_type": "non_financial"}],
                "loans": [loan("WC", "CP", 125_000)],
                "trades": [],
                "netting_sets": [],
                "fx_rates": [{"currency_from": "USD", "currency_to": "GBP", "rate": 0.8}],
            }
            for ref, n, v, days, buy in [
                ("SALE", 1_000_000, v1, 730, True),
                ("BUY", qty, v2, 1095, False),
            ]:
                ns = ref if separate else "BILATERAL"
                book["trades"].append(
                    {
                        "trade_id": ref,
                        "asset_class": "fx",
                        "transaction_type": "derivative",
                        "netting_set_id": ns,
                        "currency": "GBP",
                        "notional": n,
                        "currency_leg2": "USD",
                        "notional_leg2": n / 0.8,
                        "mtm_value": v,
                        "start_date": AS_OF,
                        "maturity_date": AS_OF + timedelta(days=days),
                        "is_long": buy,
                    }
                )
                if not any(row["netting_set_id"] == ns for row in book["netting_sets"]):
                    book["netting_sets"].append(
                        {
                            "netting_set_id": ns,
                            "counterparty_reference": "CP",
                            "is_legally_enforceable": True,
                            "is_margined": False,
                        }
                    )
            ccr = (
                ead(v1, 0.04 * 1e6) + ead(v2, 0.04 * qty)
                if separate
                else ead(v1 + v2, 0.04 * abs(1e6 - qty))
            )
            yield Case(
                "Working-capital loan with two FX hedges",
                f"{label}, {'separate sets' if separate else 'one set'}",
                {
                    "loan": 125_000,
                    "long_gbp_notional": 1e6,
                    "short_gbp_notional": qty,
                    "long_mtm": v1,
                    "short_mtm": v2,
                    "separate_sets": separate,
                },
                book,
                125_000 + ccr,
                125_000 + ccr,
                [
                    sa("0070", "0200", 125_000),
                    sa("0110", "0200", ccr),
                    sa("0010", "0235", 125_000 + ccr),
                    sa("0010", "0235", 125_000 + ccr, "0008"),
                    sa("0230", "0235", 125_000 + ccr),
                    sa("0230", "0235", 125_000 + ccr, "0008"),
                    Cell("OF07.00.01.02", "0001", "0010", "0210", ccr),
                    Cell("OF07.00.01.02", "0008", "0110", "0211", ccr),
                ],
                expected_warnings=frozenset({"CCR030"}),
            )


FAMILIES = (
    syndicated_amendments,
    crystallisation,
    effective_cover,
    connected_smes,
    default_and_provision,
    property_revaluation,
    shared_cross_border,
    airb_floor,
    pool_and_cards,
    derivatives,
)
