//! Non-elementwise RWA expressions. Both require the complete input relation.
use polars::prelude::*;
use pyo3::prelude::*;
use pyo3_polars::derive::polars_expr;
use std::collections::HashMap;

#[pymodule]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("PLUGIN_API", 1)
}

// Mirror order_free_sum().over(key) for the hierarchy's Float64 amounts.
// Sorting and adding from +0.0 in order is essential for spill, permutation
// and signed-zero parity. Never use a parallel or reassociated reduction.
#[polars_expr(output_type=Float64)]
fn ordered_window(inputs: &[Series]) -> PolarsResult<Series> {
    polars_ensure!(inputs.len() == 2 && inputs[0].len() == inputs[1].len(), ComputeError: "expected equal length keys and amounts");
    let keys = inputs[0].str()?;
    let amounts = inputs[1].f64()?;
    let n = keys.len();
    let mut ids = HashMap::with_capacity(n / 3);
    let mut positions = Vec::with_capacity(n);
    let mut buckets: Vec<Vec<f64>> = Vec::new();
    for (key, amount) in keys.iter().zip(amounts.iter()) {
        let id = *ids.entry(key).or_insert_with(|| {
            buckets.push(Vec::new());
            buckets.len() - 1
        });
        positions.push(id);
        if let Some(value) = amount {
            buckets[id].push(value);
        }
    }
    drop(ids);
    let totals: Vec<_> = buckets
        .into_iter()
        .map(|mut bucket| {
            // Polars places NaNs last. Nulls contribute nothing, including
            // groups with no observed amount.
            bucket.sort_unstable_by(|a, b| {
                a.partial_cmp(b)
                    .unwrap_or_else(|| a.is_nan().cmp(&b.is_nan()))
            });
            bucket.into_iter().fold(0.0, |total, amount| total + amount)
        })
        .collect();
    let out: Vec<_> = positions.into_iter().map(|id| totals[id]).collect();
    Ok(Series::new("sum".into(), out))
}

// Match _residual_fill after the existing global priority and tie-break sort.
// None is a genuine map key, and a missing item starts with zero supply.
#[polars_expr(output_type=Float64)]
fn residual_fill(inputs: &[Series]) -> PolarsResult<Series> {
    polars_ensure!(inputs.len() == 6, ComputeError: "expected six claim columns");
    let n = inputs[0].len();
    polars_ensure!(inputs.iter().all(|s| s.len() == n), ComputeError: "inconsistent lengths");
    let item = inputs[0].str()?;
    let kind = inputs[1].str()?;
    let beneficiary = inputs[2].str()?;
    let value = inputs[3].f64()?;
    let demand = inputs[4].f64()?;
    let cap = inputs[5].f64()?;
    let mut cash = HashMap::new();
    let mut needs = HashMap::new();
    let mut out = Vec::with_capacity(n);
    let keys = item.iter().zip(kind.iter()).zip(beneficiary.iter());
    let amounts = value.iter().zip(demand.iter()).zip(cap.iter());
    for (((c, k), b), ((v, d), limit)) in keys.zip(amounts) {
        let (Some(d), Some(limit)) = (d, limit) else {
            polars_bail!(ComputeError: "null demand or cap");
        };
        let left = cash.entry(c).or_insert(v.unwrap_or(0.0));
        let need = needs.entry((k, b)).or_insert(d);
        // Use the same comparison order as Python's min, also for NaN.
        let mut take = *left;
        if *need < take {
            take = *need;
        }
        if limit < take {
            take = limit;
        }
        if take < 1e-9 {
            take = 0.0;
        }
        *left -= take;
        *need -= take;
        out.push(take);
    }
    Ok(Series::new("_slice".into(), out))
}
