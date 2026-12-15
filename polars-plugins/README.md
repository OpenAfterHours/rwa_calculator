# Optional Polars expressions for RWA calculations

The standard installation runs without Rust tooling or this wheel. To build the
optional wheel locally, use a Rust toolchain with edition 2024 support, the
platform linker and a Python 3.13 environment. Run from the repository root.

```sh
uv sync --locked --python 3.13
uv pip install --no-deps ./polars-plugins
uv run --no-sync python -c "from rwa_calc.engine.kernels.polars_plugins import plugin_library; print(plugin_library())"
uv run --no-sync pytest -n0 tests/unit/engine/test_polars_acceleration.py
```

The printed path should point at the installed extension. A normal `uv sync`
can remove additional packages. Use `uv run --no-sync` for this environment.
On a build host with limited memory, set `CARGO_BUILD_JOBS=1` before installation.
The first build compiles Polars and can take several minutes. To return to the
reference implementation, run `uv pip uninstall rwa-calc-polars` and start a new
Python process.

## Execution contract

- The wheel targets Python Polars 2.2.0 and the locked Rust dependencies.
  Other Python Polars versions use the standard expressions. An installed
  but broken or incompatible extension raises an error. Upgrade the Python
  version check, wheel requirement and Rust lock together after rerunning
  parity and end-to-end benchmarks.
- `ordered_window` handles the two Float64 lending-group measures in the
  in-memory hierarchy when at least 4,096 lead groups are already known.
  The built-in Polars windows remain in use for smaller or unmapped rosters
  and spill runs. A roster is a workload estimate. The number of active
  groups can be smaller than the number of mapped leads.
- `residual_fill` handles at least 1,500 claims in full allocation and warm
  loan quotes. The caller sorts globally first. Both supplies and beneficiary
  demands are shared across rows. Only the small list of missing references
  is converted to Python for diagnostics on the native path.
- Both expressions require the complete relation. They must never be marked
  elementwise or run independently on arbitrary batches. Peak working memory
  grows with the input. The wheel contains no regulatory tables.

The cutoffs are execution choices. Before changing them, compare exact ledgers,
diagnostics, expected loss and floor summaries with the reference calculation.
Measure both a few large groups and many small groups. The Rust sum has a
higher cost than the built-in expression on some low-cardinality workloads.
