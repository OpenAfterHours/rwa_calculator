"""PRA001 SA-CCR material risk assignments and CCP capital detail (Annex II §3.9)."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import polars as pl

from rwa_calc.data.column_spec import cast_to_declared
from rwa_calc.reporting.corep import ccr_layouts as layout

if TYPE_CHECKING:
    from datetime import date

    from rwa_calc.reporting.corep.source_plan import SourcePlan


_CATEGORY_ROWS = {
    "interest_rate": ("0050", "0060"),
    "fx": ("0120", "0130"),
    "credit": ("0190", "0200"),
    "equity": ("0230", "0240"),
    "commodity": ("0270", "0280"),
    "other": ("0340",),
}
_COMMODITY_ROWS = {
    "energy": "0290",
    "metals": "0300",
    "agricultural": "0310",
    "climate": "0320",
    "other": "0330",
}
_TRADE_KEY = ["netting_set_id", "trade_id"]


def as_date(frame: pl.DataFrame, column: str) -> pl.Expr:
    """Read a control file's date column, which a CSV source supplies as text.

    The control readers load CSV with ``infer_schema=False``, so every column of
    a CSV source is String, while a parquet source carries real dates. Strict:
    an unreadable date raises rather than passing as a blank. A column the
    source does not carry is left for Polars to report by name.
    """
    return cast_to_declared(column, frame.schema.get(column, pl.Date), pl.Date, strict=True)


def dated_source(frame: pl.DataFrame, end: date, required: tuple[str, ...]) -> pl.DataFrame:
    """The dated source reference is mandatory; blank, stale or absent records fail."""
    required_cols = {"reference_date", "source_ref", *required}
    if absent := required_cols - set(frame.columns):
        raise ValueError(f"Missing reporting source columns: {sorted(absent)}")
    frame = frame.with_columns(as_date(frame, "reference_date"))
    if frame.filter(
        (pl.col("reference_date") != end).fill_null(True)
        | (pl.col("source_ref").cast(pl.String).str.strip_chars().fill_null("") == "")
    ).height:
        raise ValueError(
            "Every CCR source record requires a current reporting date and source reference"
        )
    return frame


def _drivers(trades: pl.DataFrame, evidence: pl.DataFrame, end: date) -> pl.DataFrame:
    keys = [*_TRADE_KEY, "risk_category"]
    frame = dated_source(
        evidence,
        end,
        (
            *keys,
            "hedging_set",
            "currency",
            "second_currency",
            "reference_type",
            "commodity_group",
            "hedging_set_addon",
        ),
    )
    frame = frame.with_columns(pl.col("hedging_set_addon").cast(pl.Float64))
    if frame.select(keys).is_duplicated().any():
        raise ValueError("Duplicate trade/risk-category mapping in C 34.03 source")
    if frame.filter(
        ~pl.col("risk_category").is_in(list(_CATEGORY_ROWS)).fill_null(False)
        | (pl.col("hedging_set").cast(pl.String).str.strip_chars().fill_null("") == "")
        | (pl.col("hedging_set_addon") < 0)
        | (~pl.col("hedging_set_addon").is_finite())
    ).height:
        raise ValueError("Invalid C 34.03 risk category, hedging set or add-on")
    scope = trades.select(*_TRADE_KEY, pl.col("asset_class").alias("risk_category"))
    if (
        scope.join(frame, on=keys, how="anti").height
        or frame.join(scope, on=_TRADE_KEY, how="anti").height
    ):
        raise ValueError(
            "C 34.03 source must cover every calculated trade and primary risk exactly"
        )
    currencies = pl.col("currency").cast(pl.String).str.contains(r"^[A-Z]{3}$").fill_null(False)
    second = pl.col("second_currency").cast(pl.String).str.contains(r"^[A-Z]{3}$").fill_null(False)
    if frame.filter(
        (pl.col("risk_category").is_in(["interest_rate", "fx"]) & ~currencies)
        | (
            (pl.col("risk_category") == "fx")
            & (~second | (pl.col("currency") == pl.col("second_currency")))
        )
        | (
            pl.col("risk_category").is_in(["credit", "equity"])
            & ~pl.col("reference_type").is_in(["single", "multiple"]).fill_null(False)
        )
        | (
            (pl.col("risk_category") == "commodity")
            & ~pl.col("commodity_group").is_in(list(_COMMODITY_ROWS)).fill_null(False)
        )
    ).height:
        raise ValueError(
            "C 34.03 requires relevant ISO currencies, single/multiple names and commodity groups"
        )
    if (
        frame.group_by("netting_set_id", "risk_category", "hedging_set")
        .agg(pl.col("hedging_set_addon").n_unique().alias("n"))
        .filter(pl.col("n") != 1)
        .height
    ):
        raise ValueError("Conflicting C 34.03 add-on within one hedging set")
    frame = frame.with_columns(
        pl.when(pl.col("risk_category") == "fx")
        .then(pl.min_horizontal("currency", "second_currency"))
        .otherwise(pl.col("currency"))
        .alias("first_currency"),
        pl.when(pl.col("risk_category") == "fx")
        .then(pl.max_horizontal("currency", "second_currency"))
        .alias("pair_currency"),
    )
    return frame.join(
        trades.select(*_TRADE_KEY, "notional", "mtm_value"), on=_TRADE_KEY
    ).with_columns(pl.len().over(_TRADE_KEY).alias("risk_count"))


def _measures(population: pl.DataFrame, row: str, trace: SourcePlan | None) -> dict[str, float]:
    group = [col for col in ("netting_set_id", "risk_category", "hedging_set") if col in population]
    groups = population.group_by(group).agg(
        pl.col("mtm_value").sum(),
        *[pl.col(k) for k in ("source_ref", "trade_id") if trace is not None and k in population],
    )
    mtm = groups["mtm_value"]
    trades = population.unique(_TRADE_KEY)
    if trace is not None:
        trace.bind(row, "0030", trades, "distinct trade", pl.lit(1.0))
        trace.bind(row, "0040", trades, "distinct trade", pl.col("notional").abs())
        trace.bind(row, "0050", groups, "hedging set", pl.col("mtm_value").clip(lower_bound=0))
        trace.bind(row, "0060", groups, "hedging set", -pl.col("mtm_value").clip(upper_bound=0))
    return {
        "0030": float(trades.height),
        "0040": float(trades["notional"].abs().sum()),
        "0050": float(mtm.clip(lower_bound=0).sum()),
        "0060": -float(mtm.clip(upper_bound=0).sum()),
    }


def _addon(frame: pl.DataFrame) -> float | None:
    keys = ["netting_set_id", "risk_category", "hedging_set"]
    sets = frame.unique(keys)
    if "hedging_set_addon" not in sets or sets["hedging_set_addon"].null_count():
        return None
    return float(sets["hedging_set_addon"].sum())


def saccr_details(
    sets: pl.DataFrame,
    drivers: pl.DataFrame | None,
    end: date | None,
    missing: list[str],
    *,
    trace: SourcePlan | None = None,
) -> dict[str, pl.DataFrame]:
    """Count a multi-risk trade once in total and once in each relevant risk category."""
    if "ccr_trade_detail" not in sets or sets.is_empty():
        return {}
    nets = sets.unique("source_netting_set_id")
    trades = (
        nets.select(pl.col("source_netting_set_id").alias("netting_set_id"), "ccr_trade_detail")
        .explode("ccr_trade_detail", empty_as_null=True)
        .unnest("ccr_trade_detail")
        .drop_nulls("trade_id")
    )
    if trades.is_empty():
        return {}
    supplied = drivers is not None and end is not None
    if drivers is not None and end is not None:
        mapped = _drivers(trades, drivers, end)
    else:
        # A primary driver does not prove that the trade has only one material risk.
        mapped = trades.with_columns(pl.col("asset_class").alias("risk_category"))
        missing.append(
            "C 34.03: source-confirmed material risk mappings, hedging sets and ranked breakdowns"
        )
    values: dict[str, dict[str, str | float | None]] = {
        "0010": dict(_measures(trades, "0010", trace))
    }
    total = float(nets["addon_aggregate"].sum()) if "addon_aggregate" in nets else None
    values["0010"]["0070"] = total
    if trace is not None and total is not None:
        trace.bind("0010", "0070", nets, "netting set", "addon_aggregate")

    def record(row: str, pop: pl.DataFrame, addon: float | None = None) -> None:
        if pop.height:
            vals = dict(_measures(pop, row, trace))
            if addon is not None:
                vals["0070"] = addon
                if trace is not None:
                    if _addon(pop) is not None:
                        keys = ["netting_set_id", "risk_category", "hedging_set"]
                        addon_groups = pop.group_by(keys).agg(
                            pl.col("hedging_set_addon").first(),
                            pl.col("trade_id"),
                            *([pl.col("source_ref")] if "source_ref" in pop else []),
                        )
                        trace.bind(row, "0070", addon_groups, "hedging set", "hedging_set_addon")
                    else:
                        category = pop["risk_category"][0]
                        by_category = nets.select(
                            "source_netting_set_id",
                            pl.col("addon_by_asset_class").struct.field(category).alias("addon"),
                        )
                        trace.bind(row, "0070", by_category, f"{category} netting set", "addon")
            values[row] = {
                k: v for k, v in vals.items() if k in layout.C34_03_CELLS[row] and v is not None
            }

    for category, rows in _CATEGORY_ROWS.items():
        subset = mapped.filter(pl.col("risk_category") == category)
        if subset.is_empty():
            continue
        amt = _addon(subset)
        if (
            amt is None
            and "addon_by_asset_class" in nets
            and category in nets["addon_by_asset_class"].struct.fields
        ):
            amt = float(nets["addon_by_asset_class"].struct.field(category).sum())
        record(rows[0], subset, amt)
        if not supplied:
            continue
        if len(rows) > 1:
            record(rows[1], subset.filter(pl.col("risk_count") == 1))
        if category in ("interest_rate", "fx"):
            ranking = (
                subset.group_by("first_currency", "pair_currency")
                .agg(pl.col("mtm_value").abs().sum().alias("size"))
                .sort(["size", "first_currency", "pair_currency"], descending=[True, False, False])
                .head(5)
            )
            for i, (first, second, _) in enumerate(ranking.iter_rows()):
                pop = subset.filter(
                    (pl.col("first_currency") == first) & pl.col("pair_currency").eq_missing(second)
                )
                row = f"{(7 if category == 'interest_rate' else 14) * 10 + i * 10:04}"
                rank_addon = _addon(pop) if ranking.height > 1 else amt
                if rank_addon is None:
                    missing.append(
                        f"C 34.03: independently allocated add-on for currency rank {row}"
                    )
                record(row, pop, rank_addon)
                values[row]["0010"] = first
                if second is not None:
                    values[row]["0020"] = second
        if category in ("credit", "equity"):
            offset = 21 if category == "credit" else 25
            for i, name in enumerate(("single", "multiple")):
                record(f"{(offset + i) * 10:04}", subset.filter(pl.col("reference_type") == name))
        if category == "commodity":
            for kind, row in _COMMODITY_ROWS.items():
                pop = subset.filter(pl.col("commodity_group") == kind)
                if pop.height and _addon(pop) is None:
                    missing.append(f"C 34.03: independently allocated add-on for {kind}")
                record(row, pop, _addon(pop))
    if supplied:
        for row, keep in (
            ("0020", pl.col("risk_count") == 2),
            ("0030", pl.col("risk_count") == 3),
            ("0040", pl.col("risk_count") > 3),
        ):
            # The multi-risk split counts each contract only once on its primary mapping.
            primary = mapped.filter(keep).join(
                trades.select(*_TRADE_KEY, pl.col("asset_class").alias("risk_category")),
                on=[*_TRADE_KEY, "risk_category"],
            )
            record(row, primary)
        category_total = sum(
            float(values.get(rows[0], {}).get("0070") or 0) for rows in _CATEGORY_ROWS.values()
        )
        if total is not None and not math.isclose(
            category_total, total, rel_tol=1e-9, abs_tol=1e-6
        ):
            missing.append(
                f"C 34.03: source category add-ons {category_total:g} disagree with calculated total {total:g}"
            )
    cols = sorted({c for v in values.values() for c in v})
    schema = {
        "row_ref": pl.String,
        "row_name": pl.String,
        **{c: pl.String if c in ("0010", "0020") else pl.Float64 for c in cols},
    }
    return {
        "sa_ccr": pl.DataFrame(
            [
                {"row_ref": r, "row_name": layout.C34_03_ROWS[r], **v}
                for r, v in sorted(values.items())
            ],
            schema=schema,
        )
    }


def ccp_breakdown(
    source: pl.DataFrame,
    end: date,
    trades: pl.DataFrame,
    rwa: str,
    capital: pl.LazyFrame,
    missing: list[str],
    *,
    trace: SourcePlan | None = None,
) -> dict[str, dict[str, float]]:
    """Reconcile OTC/ETD/SFT/cross-product trade exposures, and separate CCP initial margin."""
    frame = dated_source(
        source,
        end,
        ("counterparty_reference", "netting_set_id", "ccp_kind", "position", "exposure", "rwea"),
    ).with_columns(pl.col("exposure", "rwea").cast(pl.Float64))
    kinds = {
        "otc": 30,
        "exchange_traded": 40,
        "sft": 50,
        "cross_product": 60,
        "segregated_im": 70,
        "unsegregated_im": 80,
    }
    if (
        frame["source_ref"].n_unique() != frame.height
        or frame.filter(
            ~pl.col("ccp_kind").is_in(["qccp", "non_qccp"]).fill_null(False)
            | ~pl.col("position").is_in(list(kinds)).fill_null(False)
            | (~pl.col("exposure").is_finite()).fill_null(True)
            | (pl.col("exposure") < 0)
            | (~pl.col("rwea").is_finite()).fill_null(True)
            | (pl.col("rwea") < 0)
            | ((pl.col("position") == "segregated_im") & (pl.col("rwea") != 0))
        ).height
    ):
        raise ValueError("Invalid C 34.10 position, CCP type, source key, exposure or RWEA")
    # Non-segregated initial margin can have its own credit capital. Reconcile
    # the reported RWEA to its separate booked exposure before allowing filing.
    charged = frame.filter((pl.col("position") == "unsegregated_im") & (pl.col("rwea") > 0))
    if charged.height:
        if (
            "capital_exposure_reference" not in charged
            or charged["capital_exposure_reference"].null_count()
        ):
            missing.append(
                "C 34.10: link charged initial margin to a separate booked exposure included in own funds"
            )
        else:
            keys = ["counterparty_reference", "capital_exposure_reference"]
            claimed = charged.group_by(keys).agg(pl.col("exposure", "rwea").sum())
            booked = (
                capital.filter(
                    ~pl.col("risk_type")
                    .is_in(["CCR_DERIVATIVE", "CCR_SFT", "CCR_DEFAULT_FUND"])
                    .fill_null(False)
                )
                .select(
                    "counterparty_reference",
                    pl.col("exposure_reference").alias("capital_exposure_reference"),
                    "ead_final",
                    rwa,
                )
                .join(claimed.lazy().select(keys), on=keys)
                .group_by(keys)
                .agg(pl.col("ead_final", rwa).sum())
                .collect()
            )
            check = claimed.join(booked, on=keys, how="left")
            if check.filter(
                pl.col(rwa).is_null()
                | ((pl.col(rwa) - pl.col("rwea")).abs() > 1e-6 + pl.col(rwa).abs() * 1e-9)
                | (
                    (pl.col("ead_final") - pl.col("exposure")).abs()
                    > 1e-6 + pl.col("ead_final").abs() * 1e-9
                )
            ).height:
                raise ValueError(
                    "C 34.10 initial margin does not reconcile to the booked exposure and RWEA in own funds"
                )
    trade_rows = frame.filter(
        pl.col("position").is_in(["otc", "exchange_traded", "sft", "cross_product"])
    )
    keys = ["counterparty_reference", "netting_set_id", "ccp_kind"]
    classified = trade_rows.join(
        trades.select(
            pl.col("source_netting_set_id").alias("netting_set_id"), "risk_type"
        ).unique(),
        on="netting_set_id",
    )
    if classified.filter(
        ((pl.col("position") == "sft") & (pl.col("risk_type") != "CCR_SFT"))
        | (
            pl.col("position").is_in(["otc", "exchange_traded"])
            & (pl.col("risk_type") != "CCR_DERIVATIVE")
        )
    ).height:
        raise ValueError("C 34.10 trade venue is inconsistent with derivative or SFT source")
    amounts = trade_rows.group_by(keys).agg(pl.col("exposure", "rwea").sum())
    actual = (
        trades.select(
            "counterparty_reference",
            pl.col("source_netting_set_id").alias("netting_set_id"),
            pl.when(pl.col("cp_is_qccp"))
            .then(pl.lit("qccp"))
            .otherwise(pl.lit("non_qccp"))
            .alias("ccp_kind"),
            "ead_final",
            rwa,
        )
        .group_by(keys)
        .agg(pl.col("ead_final", rwa).sum())
    )
    match = actual.join(amounts, on=keys, how="full", coalesce=True)
    if match.filter(
        ~(pl.col("ead_final") - pl.col("exposure"))
        .abs()
        .le(1e-6 + pl.col("ead_final").abs() * 1e-9)
        .fill_null(False)
        | ~(pl.col(rwa) - pl.col("rwea")).abs().le(1e-6 + pl.col(rwa).abs() * 1e-9).fill_null(False)
    ).height:
        raise ValueError(
            "C 34.10 trade venue breakdown does not reconcile to each calculated CCP netting set"
        )
    values = {}
    for (ccp, position), chunk in frame.group_by("ccp_kind", "position"):
        row = f"{(0 if ccp == 'qccp' else 100) + kinds[position]:04}"
        values[row] = {"0010": float(chunk["exposure"].sum())}
        if trace is not None:
            trace.bind(row, "0010", chunk, "CCP position", "exposure")
        if position != "segregated_im":
            values[row]["0020"] = float(chunk["rwea"].sum())
            if trace is not None:
                trace.bind(row, "0020", chunk, "CCP position", "rwea")
    return values


def approach_controls(
    source: pl.DataFrame, end: date, sets: pl.DataFrame, *, include_source: bool = False
) -> pl.DataFrame:
    """Reconcile pre-CRM and post-CRM values, before CVA loss deductions, at netting-set grain."""
    measures = ("pre_crm_exposure", "post_crm_exposure")
    margins = ("vm_signed", "nica_signed")
    frame = dated_source(
        source,
        end,
        (
            "netting_set_id",
            *measures,
            *margins,
            "market_value",
            "margin_agreement_id",
            "wrong_way_risk",
        ),
    ).with_columns(
        pl.col(*measures, *margins, "market_value").cast(pl.Float64),
        pl.col("wrong_way_risk")
        .cast(pl.String)
        .str.to_lowercase()
        .replace_strict({"true": True, "false": False}, return_dtype=pl.Boolean),
    )
    ledger = sets.with_columns(pl.col("source_netting_set_id").alias("netting_set_id"))
    keys = ["netting_set_id"]
    if "method" in frame.columns:
        ledger = ledger.with_columns(
            pl.when(pl.col("risk_type") == "CCR_DERIVATIVE")
            .then(pl.lit("sa_ccr"))
            .otherwise(pl.lit("fccm_sft"))
            .alias("method")
        )
        keys.append("method")
    elif (
        ledger.group_by("netting_set_id")
        .agg(pl.col("risk_type").n_unique().alias("methods"))
        .filter(pl.col("methods") > 1)
        .height
    ):
        raise ValueError(
            "C 34.02 controls require a method discriminator for netting-set identifiers shared across products"
        )
    required = ledger.select(keys).unique()
    if (
        frame.select(keys).is_duplicated().any()
        or required.join(frame, on=keys, how="anti").height
        or frame.join(required, on=keys, how="anti").height
        or frame.filter(
            pl.any_horizontal(
                (~pl.col(*measures).is_finite()).fill_null(True) | (pl.col(*measures) < 0)
            )
            | pl.col("wrong_way_risk").is_null()
            | pl.any_horizontal((~pl.col(*margins, "market_value").is_finite()).fill_null(True))
            | (
                (
                    pl.col("margin_agreement_id").cast(pl.String).str.strip_chars().fill_null("")
                    == ""
                )
                & pl.any_horizontal(pl.col(*margins) != 0)
            )
        ).height
    ):
        raise ValueError(
            "C 34.02 requires complete unique, nonnegative pre/post-CRM netting-set controls"
        )
    enriched = ledger.join(
        frame.select(
            *keys,
            *(("source_ref", "reference_date") if include_source else ()),
            *measures,
            *margins,
            "margin_agreement_id",
            "market_value",
            "wrong_way_risk",
        ),
        on=keys,
    )

    if (
        "ccr_cmv" in enriched
        and enriched.filter(
            pl.col("ccr_cmv").is_not_null()
            & (
                (pl.col("ccr_cmv") - pl.col("market_value")).abs()
                > 1e-6 + pl.col("ccr_cmv").abs() * 1e-9
            )
        ).height
    ):
        raise ValueError("C 34.02 signed market values disagree with measured netting-set CMV")
    return enriched.with_columns(pl.col("market_value").alias("ccr_cmv"))
