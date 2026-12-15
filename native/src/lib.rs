//! Ordered, two-sided collateral allocation. The caller owns the priority order.
#![forbid(unsafe_code)]
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use std::collections::HashMap;

#[pyfunction]
fn residual_fill(
    collateral: Vec<Bound<'_, PyAny>>,
    kinds: Vec<Bound<'_, PyAny>>,
    references: Vec<Bound<'_, PyAny>>,
    values: Vec<Option<f64>>,
    demands: Vec<f64>,
    caps: Vec<f64>,
) -> PyResult<Vec<f64>> {
    let n = collateral.len();
    if [
        kinds.len(),
        references.len(),
        values.len(),
        demands.len(),
        caps.len(),
    ]
    .iter()
    .any(|&len| len != n)
    {
        return Err(PyValueError::new_err(
            "inconsistent collateral link lengths",
        ));
    }
    let mut supply = HashMap::with_capacity(n);
    let mut demand = HashMap::with_capacity(n);
    let mut slices = Vec::with_capacity(n);
    for i in 0..n {
        let s = supply
            .entry(collateral[i].extract::<Option<&str>>()?)
            .or_insert(values[i].unwrap_or(0.0));
        let key = (
            kinds[i].extract::<Option<&str>>()?,
            references[i].extract::<Option<&str>>()?,
        );
        let d = demand.entry(key).or_insert(demands[i]);
        // Match Python min's left-to-right comparisons, including signed zero and NaN.
        let mut take = *s;
        if *d < take {
            take = *d;
        }
        if caps[i] < take {
            take = caps[i];
        }
        if take < 1e-9 {
            take = 0.0;
        }
        *s -= take;
        *d -= take;
        slices.push(take);
    }
    Ok(slices)
}

#[pymodule]
fn rwa_calc_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("ALLOCATION_API", 1)?;
    m.add_function(wrap_pyfunction!(residual_fill, m)?)
}
