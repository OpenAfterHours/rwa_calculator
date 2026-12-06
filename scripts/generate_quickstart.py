"""Build the downloadable quick-start portfolio and its registry-derived file list.

Run from the repository root with `uv run python -m scripts.generate_quickstart`.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from tests.fixtures.api_validation.build_mandatory_only import write_mandatory_minimum

from rwa_calc.config.data_sources import DataSourceRegistry

GUIDE = Path(__file__).resolve().parents[1] / "docs" / "getting-started"


def main() -> None:
    """Package the same one-loan fixture exercised by the public API tests."""
    paths = sorted(DataSourceRegistry().get_mandatory("parquet"))
    with TemporaryDirectory() as temp_dir:
        portfolio = write_mandatory_minimum(Path(temp_dir))
        files = {path.as_posix(): (portfolio / path).read_bytes() for path in paths}
    files["run_sample.py"] = (GUIDE / "run_sample.py").read_bytes()
    with ZipFile(GUIDE / "sample-portfolio.zip", "w") as archive:
        for name, content in files.items():
            entry = ZipInfo(f"sample-portfolio/{name}")
            entry.external_attr = 0o644 << 16
            archive.writestr(entry, content, compress_type=ZIP_DEFLATED)
    (GUIDE / "required-files.txt").write_text(
        "".join(f"{path.as_posix()}\n" for path in paths), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
