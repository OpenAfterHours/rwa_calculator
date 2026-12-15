# Optional collateral allocation kernel

The existing Polars pipeline resolves and sorts claims. Only the ordered walk
that shares finite balances across successive claims is compiled. The Python
implementation remains the reference and runs for fewer than 4,096 links or
when the extension is absent. That threshold keeps import overhead off small
books. An incompatible installed extension raises an error.

Build locally from the repository root with a stable Rust toolchain and Python
3.13 or newer. The optional wheel is separate from the two published packages.

```sh
uv sync --locked
uv pip install ./native
uv run --no-sync pytest -n0 tests/unit/crm/test_native_fill.py tests/unit/crm/test_collateral_link_allocation.py
uv run --no-sync python native/benchmark.py
```

Use `uv pip uninstall rwa-calc-native` to return to the Python path. A normal
exact `uv sync` can also remove the optional wheel.

The benchmark alternates implementations, excludes one warm-up each and
reports six-sample medians. It includes the join-free synthetic claim plan,
sorting, Python lists, the extension boundary and construction of the output.
It checks every result before publishing timings. These numbers describe the
allocation step. Measure the full book separately before deployment.
