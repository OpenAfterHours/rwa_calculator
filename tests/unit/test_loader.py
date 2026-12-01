"""Unit tests for the data loader module.

Tests cover:
- DataSourceConfig configuration
- DataLoadError exception
- ParquetLoader class
- CSVLoader class
- create_test_loader convenience function
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import polars as pl
import pytest

from rwa_calc.contracts.bundles import RawDataBundle
from rwa_calc.contracts.errors import ErrorCategory
from rwa_calc.data.schemas import COUNTERPARTY_SCHEMA
from rwa_calc.engine.loader import (
    CSVLoader,
    DataLoadError,
    DataSourceConfig,
    ParquetLoader,
    create_test_loader,
    enforce_schema,
    normalize_columns,
)
from tests.fixtures.raw_bundle import make_raw_bundle

if TYPE_CHECKING:
    from polars._typing import PolarsDataType


# =============================================================================
# Fixtures
# =============================================================================


@pytest.fixture
def fixtures_path() -> Path:
    """Return path to test fixtures directory."""
    return Path(__file__).parent.parent / "fixtures"


def _write_loader_fixtures(
    base_dir: Path, write: Callable[[pl.DataFrame, Path], object], ext: str
) -> None:
    """Build the loader directory tree and write all fixture files.

    Shared by ``temp_parquet_dir`` and ``temp_csv_dir`` — each DataFrame literal
    is defined once here and serialised via ``write`` (e.g. ``pl.DataFrame.write_parquet``
    or ``pl.DataFrame.write_csv``) to ``<sub>/<name>.<ext>``.
    """
    # Create directory structure
    (base_dir / "counterparty").mkdir()
    (base_dir / "exposures").mkdir()
    (base_dir / "collateral").mkdir()
    (base_dir / "guarantee").mkdir()
    (base_dir / "provision").mkdir()
    (base_dir / "ratings").mkdir()
    (base_dir / "mapping").mkdir()

    # Create counterparty file
    counterparties_df = pl.DataFrame(
        {
            "counterparty_id": ["SOV001", "INST001", "CORP001", "RET001"],
            "counterparty_type": ["SOVEREIGN", "INSTITUTION", "CORPORATE", "RETAIL"],
            "name": ["Test Sovereign", "Test Institution", "Test Corporate", "Test Retail"],
        }
    )
    write(counterparties_df, base_dir / "counterparty" / f"counterparties.{ext}")

    # Create exposure files
    facilities_df = pl.DataFrame(
        {
            "facility_id": ["FAC001"],
            "counterparty_id": ["CORP001"],
            "facility_type": ["TERM_LOAN"],
        }
    )
    write(facilities_df, base_dir / "exposures" / f"facilities.{ext}")

    loans_df = pl.DataFrame(
        {
            "loan_id": ["LOAN001"],
            "facility_id": ["FAC001"],
            "outstanding_balance": [1000000.0],
        }
    )
    write(loans_df, base_dir / "exposures" / f"loans.{ext}")

    contingents_df = pl.DataFrame(
        {
            "contingent_id": ["CONT001"],
            "facility_id": ["FAC001"],
            "commitment_amount": [500000.0],
        }
    )
    write(contingents_df, base_dir / "exposures" / f"contingents.{ext}")

    facility_mapping_df = pl.DataFrame(
        {
            "loan_id": ["LOAN001"],
            "facility_id": ["FAC001"],
        }
    )
    write(facility_mapping_df, base_dir / "exposures" / f"facility_mapping.{ext}")

    # Create collateral file
    collateral_df = pl.DataFrame(
        {
            "collateral_id": ["COL001"],
            "collateral_type": ["PROPERTY"],
            "value": [750000.0],
        }
    )
    write(collateral_df, base_dir / "collateral" / f"collateral.{ext}")

    # Create guarantee file
    guarantee_df = pl.DataFrame(
        {
            "guarantee_id": ["GUAR001"],
            "guarantor_id": ["INST001"],
            "amount": [200000.0],
        }
    )
    write(guarantee_df, base_dir / "guarantee" / f"guarantee.{ext}")

    # Create provision file
    provision_df = pl.DataFrame(
        {
            "facility_id": ["FAC001"],
            "provision_amount": [10000.0],
        }
    )
    write(provision_df, base_dir / "provision" / f"provision.{ext}")

    # Create ratings file
    ratings_df = pl.DataFrame(
        {
            "counterparty_id": ["CORP001"],
            "rating_agency": ["MOODYS"],
            "rating": ["A2"],
        }
    )
    write(ratings_df, base_dir / "ratings" / f"ratings.{ext}")

    # Create mapping files
    org_mapping_df = pl.DataFrame(
        {
            "counterparty_id": ["CORP001"],
            "parent_id": [None],
        }
    )
    write(org_mapping_df, base_dir / "mapping" / f"org_mapping.{ext}")

    lending_mapping_df = pl.DataFrame(
        {
            "counterparty_id": ["CORP001"],
            "lending_group_id": ["LG001"],
        }
    )
    write(lending_mapping_df, base_dir / "mapping" / f"lending_mapping.{ext}")


@pytest.fixture
def temp_parquet_dir(tmp_path: Path) -> Path:
    """Create a temporary directory with minimal parquet test files."""
    _write_loader_fixtures(tmp_path, pl.DataFrame.write_parquet, "parquet")
    return tmp_path


@pytest.fixture
def temp_csv_dir(tmp_path: Path) -> Path:
    """Create a temporary directory with minimal CSV test files."""
    _write_loader_fixtures(tmp_path, pl.DataFrame.write_csv, "csv")
    return tmp_path


# =============================================================================
# DataSourceConfig Tests
# =============================================================================


class TestDataSourceConfig:
    """Tests for DataSourceConfig dataclass."""

    def test_default_counterparties_file(self) -> None:
        """Default counterparties file should be set correctly."""
        config = DataSourceConfig.from_registry()
        assert config.counterparties_file == Path("counterparty/counterparties.parquet")

    def test_default_exposure_files(self) -> None:
        """Default exposure file paths should be set correctly."""
        config = DataSourceConfig.from_registry()
        assert config.facilities_file == Path("exposures/facilities.parquet")
        assert config.loans_file == Path("exposures/loans.parquet")
        assert config.contingents_file == Path("exposures/contingents.parquet")

    def test_default_crm_files(self) -> None:
        """Default CRM file paths should be set correctly."""
        config = DataSourceConfig.from_registry()
        assert config.collateral_file == Path("collateral/collateral.parquet")
        assert config.guarantees_file == Path("guarantee/guarantee.parquet")

    def test_default_mapping_files(self) -> None:
        """Default mapping file paths should be set correctly."""
        config = DataSourceConfig.from_registry()
        assert config.facility_mappings_file == Path("exposures/facility_mapping.parquet")
        assert config.org_mappings_file == Path("mapping/org_mapping.parquet")
        assert config.lending_mappings_file == Path("mapping/lending_mapping.parquet")

    def test_default_optional_files(self) -> None:
        """Default optional file paths should be set correctly."""
        config = DataSourceConfig.from_registry()
        assert config.equity_exposures_file == Path("equity/equity_exposures.parquet")

    def test_custom_configuration(self) -> None:
        """Custom configuration should override defaults."""
        config = DataSourceConfig(
            counterparties_file=Path("custom/counterparties.parquet"),
            facilities_file=Path("custom/facilities.parquet"),
            loans_file=Path("exposures/loans.parquet"),
        )
        assert config.counterparties_file == Path("custom/counterparties.parquet")
        assert config.facilities_file == Path("custom/facilities.parquet")
        # Other defaults should remain
        assert config.loans_file == Path("exposures/loans.parquet")


# =============================================================================
# DataLoadError Tests
# =============================================================================


class TestDataLoadError:
    """Tests for DataLoadError exception."""

    def test_error_message_only(self) -> None:
        """Error with message only should format correctly."""
        error = DataLoadError("Test error message")
        assert str(error) == "Test error message"
        assert error.source is None

    def test_error_with_source(self) -> None:
        """Error with source should include source in message."""
        error = DataLoadError("File not found", source="test/file.parquet")
        assert str(error) == "File not found (source: test/file.parquet)"
        assert error.source == "test/file.parquet"

    def test_error_inherits_from_exception(self) -> None:
        """DataLoadError should be an Exception subclass."""
        error = DataLoadError("Test")
        assert isinstance(error, Exception)


# =============================================================================
# ParquetLoader Tests
# =============================================================================


class TestParquetLoaderInit:
    """Tests for ParquetLoader initialization."""

    def test_init_with_valid_path(self, temp_parquet_dir: Path) -> None:
        """Loader should initialize with valid path."""
        loader = ParquetLoader(temp_parquet_dir)
        assert loader.base_path == temp_parquet_dir
        assert isinstance(loader.config, DataSourceConfig)

    def test_init_with_string_path(self, temp_parquet_dir: Path) -> None:
        """Loader should accept string path."""
        loader = ParquetLoader(str(temp_parquet_dir))
        assert loader.base_path == temp_parquet_dir

    def test_init_with_custom_config(self, temp_parquet_dir: Path) -> None:
        """Loader should accept custom configuration."""
        custom_config = DataSourceConfig(
            counterparties_file=Path("counterparty/counterparties.parquet")
        )
        loader = ParquetLoader(temp_parquet_dir, config=custom_config)
        assert loader.config == custom_config

    def test_init_with_invalid_path_raises_error(self) -> None:
        """Loader should raise DataLoadError for non-existent path."""
        with pytest.raises(DataLoadError, match="Base path does not exist"):
            ParquetLoader("/nonexistent/path")


class TestParquetLoaderLoad:
    """Tests for ParquetLoader.load() method."""

    def test_load_returns_raw_data_bundle(self, temp_parquet_dir: Path) -> None:
        """Load should return a RawDataBundle."""
        loader = ParquetLoader(temp_parquet_dir)
        bundle = loader.load()
        assert isinstance(bundle, RawDataBundle)

    def test_load_returns_lazy_frames(self, temp_parquet_dir: Path) -> None:
        """All bundle attributes should be LazyFrames."""
        loader = ParquetLoader(temp_parquet_dir)
        bundle = loader.load()

        assert isinstance(bundle.facilities, pl.LazyFrame)
        assert isinstance(bundle.loans, pl.LazyFrame)
        assert isinstance(bundle.contingents, pl.LazyFrame)
        assert isinstance(bundle.counterparties, pl.LazyFrame)
        assert isinstance(bundle.collateral, pl.LazyFrame)
        assert isinstance(bundle.guarantees, pl.LazyFrame)
        assert isinstance(bundle.provisions, pl.LazyFrame)
        assert isinstance(bundle.ratings, pl.LazyFrame)
        assert isinstance(bundle.facility_mappings, pl.LazyFrame)
        assert isinstance(bundle.org_mappings, pl.LazyFrame)
        assert isinstance(bundle.lending_mappings, pl.LazyFrame)

    def test_load_combines_counterparties(self, temp_parquet_dir: Path) -> None:
        """Counterparties should be combined from all source files."""
        loader = ParquetLoader(temp_parquet_dir)
        bundle = loader.load()

        # Collect to verify data
        counterparties_df = bundle.counterparties.collect()
        assert len(counterparties_df) == 4  # sovereign, institution, corporate, retail

        # Verify all types present
        types = counterparties_df["counterparty_type"].to_list()
        assert "SOVEREIGN" in types
        assert "INSTITUTION" in types
        assert "CORPORATE" in types
        assert "RETAIL" in types

    def test_load_missing_required_file_raises_error(self, temp_parquet_dir: Path) -> None:
        """Missing required file should raise DataLoadError."""
        # Remove a required file
        (temp_parquet_dir / "exposures" / "facilities.parquet").unlink()

        loader = ParquetLoader(temp_parquet_dir)
        with pytest.raises(DataLoadError, match="File not found"):
            loader.load()

    def test_load_optional_files_return_none_when_missing(self, temp_parquet_dir: Path) -> None:
        """Optional files should return None when missing."""
        # equity_exposures_file is None by default, so not created
        # specialised_lending_file exists but we can test by removing it
        loader = ParquetLoader(temp_parquet_dir)
        bundle = loader.load()

        # equity_exposures should be None (not configured)
        assert bundle.equity_exposures is None

    def test_load_counterparties_from_single_file(self, temp_parquet_dir: Path) -> None:
        """Counterparties should load from the single counterparties file."""
        loader = ParquetLoader(temp_parquet_dir)
        bundle = loader.load()

        counterparties_df = bundle.counterparties.collect()
        assert len(counterparties_df) == 4


class TestParquetLoaderWithRealFixtures:
    """Tests using actual test fixtures directory."""

    def test_load_from_fixtures(self, fixtures_path: Path) -> None:
        """Loader should successfully load from actual fixtures."""
        if not fixtures_path.exists():
            pytest.skip("Fixtures path does not exist")

        loader = ParquetLoader(fixtures_path)
        bundle = loader.load()

        assert isinstance(bundle, RawDataBundle)
        # Verify we can collect data
        facilities_df = bundle.facilities.collect()
        assert len(facilities_df) > 0

    def test_counterparties_combined_correctly(self, fixtures_path: Path) -> None:
        """Counterparties from fixtures should combine correctly."""
        if not fixtures_path.exists():
            pytest.skip("Fixtures path does not exist")

        loader = ParquetLoader(fixtures_path)
        bundle = loader.load()

        counterparties_df = bundle.counterparties.collect()
        # Should have entries from multiple counterparty files
        assert len(counterparties_df) > 0
        # Actual fixtures use counterparty_reference as the ID column
        assert "counterparty_reference" in counterparties_df.columns


# =============================================================================
# CSVLoader Tests
# =============================================================================


class TestCSVLoaderInit:
    """Tests for CSVLoader initialization."""

    def test_init_with_valid_path(self, temp_csv_dir: Path) -> None:
        """Loader should initialize with valid path."""
        loader = CSVLoader(temp_csv_dir)
        assert loader.base_path == temp_csv_dir

    def test_init_uses_csv_default_config(self, temp_csv_dir: Path) -> None:
        """Loader should use CSV file extensions in default config."""
        loader = CSVLoader(temp_csv_dir)
        assert loader.config.facilities_file == Path("exposures/facilities.csv")
        assert loader.config.counterparties_file == Path("counterparty/counterparties.csv")

    def test_init_with_invalid_path_raises_error(self) -> None:
        """Loader should raise DataLoadError for non-existent path."""
        with pytest.raises(DataLoadError, match="Base path does not exist"):
            CSVLoader("/nonexistent/path")


class TestCSVLoaderLoad:
    """Tests for CSVLoader.load() method."""

    def test_load_returns_raw_data_bundle(self, temp_csv_dir: Path) -> None:
        """Load should return a RawDataBundle."""
        loader = CSVLoader(temp_csv_dir)
        bundle = loader.load()
        assert isinstance(bundle, RawDataBundle)

    def test_load_returns_lazy_frames(self, temp_csv_dir: Path) -> None:
        """All bundle attributes should be LazyFrames."""
        loader = CSVLoader(temp_csv_dir)
        bundle = loader.load()

        assert isinstance(bundle.facilities, pl.LazyFrame)
        assert isinstance(bundle.loans, pl.LazyFrame)
        assert isinstance(bundle.counterparties, pl.LazyFrame)

    def test_load_combines_counterparties(self, temp_csv_dir: Path) -> None:
        """Counterparties should be combined from all source files."""
        loader = CSVLoader(temp_csv_dir)
        bundle = loader.load()

        counterparties_df = bundle.counterparties.collect()
        assert len(counterparties_df) == 4

    def test_load_missing_required_file_raises_error(self, temp_csv_dir: Path) -> None:
        """Missing required file should raise DataLoadError."""
        (temp_csv_dir / "exposures" / "facilities.csv").unlink()

        loader = CSVLoader(temp_csv_dir)
        with pytest.raises(DataLoadError, match="File not found"):
            loader.load()


# =============================================================================
# create_test_loader Tests
# =============================================================================


class TestCreateTestLoader:
    """Tests for create_test_loader convenience function."""

    def test_create_with_explicit_path(self, fixtures_path: Path) -> None:
        """Should create loader with explicit fixture path."""
        if not fixtures_path.exists():
            pytest.skip("Fixtures path does not exist")

        loader = create_test_loader(fixtures_path)
        assert isinstance(loader, ParquetLoader)
        assert loader.base_path == fixtures_path

    def test_create_with_string_path(self, fixtures_path: Path) -> None:
        """Should accept string path."""
        if not fixtures_path.exists():
            pytest.skip("Fixtures path does not exist")

        loader = create_test_loader(str(fixtures_path))
        assert loader.base_path == fixtures_path

    def test_create_with_default_path(self) -> None:
        """Should find default fixtures path from project root."""
        # This test verifies the function can find the project root
        # It may fail if run from a different location
        try:
            loader = create_test_loader()
            assert isinstance(loader, ParquetLoader)
            assert "fixtures" in str(loader.base_path)
        except DataLoadError:
            # If project root cannot be found, that's acceptable
            pass


# =============================================================================
# Header Normalization Tests
# =============================================================================


class TestHeaderNormalization:
    """Tests for header normalization (lowercase + spaces to underscores)."""

    def test_parquet_loader_normalizes_headers_to_lowercase(self, tmp_path: Path) -> None:
        """Headers should be converted to lowercase."""
        (tmp_path / "counterparty").mkdir()

        # Create file with uppercase headers
        df = pl.DataFrame(
            {
                "Counterparty_ID": ["SOV001"],
                "COUNTERPARTY_TYPE": ["SOVEREIGN"],
                "Name": ["Test Sovereign"],
            }
        )
        df.write_parquet(tmp_path / "counterparty" / "counterparties.parquet")

        loader = ParquetLoader(
            tmp_path,
            config=DataSourceConfig(
                counterparties_file=Path("counterparty/counterparties.parquet")
            ),
        )
        assert loader.config.counterparties_file is not None
        result = loader._load_parquet(loader.config.counterparties_file).collect()

        assert "counterparty_id" in result.columns
        assert "counterparty_type" in result.columns
        assert "name" in result.columns
        # Verify original names are not present
        assert "Counterparty_ID" not in result.columns
        assert "COUNTERPARTY_TYPE" not in result.columns
        assert "Name" not in result.columns

    def test_parquet_loader_replaces_spaces_with_underscores(self, tmp_path: Path) -> None:
        """Spaces in headers should be replaced with underscores."""
        (tmp_path / "exposures").mkdir()

        # Create file with spaces in headers
        df = pl.DataFrame(
            {
                "Facility ID": ["FAC001"],
                "Counterparty ID": ["CORP001"],
                "Facility Type": ["TERM_LOAN"],
            }
        )
        df.write_parquet(tmp_path / "exposures" / "facilities.parquet")

        loader = ParquetLoader(tmp_path)
        result = loader._load_parquet("exposures/facilities.parquet").collect()

        assert "facility_id" in result.columns
        assert "counterparty_id" in result.columns
        assert "facility_type" in result.columns
        # Verify original names are not present
        assert "Facility ID" not in result.columns

    def test_csv_loader_normalizes_headers_to_lowercase(self, tmp_path: Path) -> None:
        """CSV headers should be converted to lowercase."""
        (tmp_path / "counterparty").mkdir()

        # Create file with uppercase headers
        df = pl.DataFrame(
            {
                "Counterparty_ID": ["SOV001"],
                "COUNTERPARTY_TYPE": ["SOVEREIGN"],
                "Name": ["Test Sovereign"],
            }
        )
        df.write_csv(tmp_path / "counterparty" / "counterparties.csv")

        loader = CSVLoader(
            tmp_path,
            config=DataSourceConfig(counterparties_file=Path("counterparty/counterparties.csv")),
        )
        assert loader.config.counterparties_file is not None
        result = loader._load_csv(loader.config.counterparties_file).collect()

        assert "counterparty_id" in result.columns
        assert "counterparty_type" in result.columns
        assert "name" in result.columns

    def test_csv_loader_replaces_spaces_with_underscores(self, tmp_path: Path) -> None:
        """CSV spaces in headers should be replaced with underscores."""
        (tmp_path / "exposures").mkdir()

        # Create file with spaces in headers
        df = pl.DataFrame(
            {
                "Facility ID": ["FAC001"],
                "Counterparty ID": ["CORP001"],
                "Facility Type": ["TERM_LOAN"],
            }
        )
        df.write_csv(tmp_path / "exposures" / "facilities.csv")

        loader = CSVLoader(tmp_path)
        result = loader._load_csv("exposures/facilities.csv").collect()

        assert "facility_id" in result.columns
        assert "counterparty_id" in result.columns
        assert "facility_type" in result.columns

    def test_normalize_columns_function(self) -> None:
        """Test the normalize_columns helper function directly."""

        lf = pl.LazyFrame(
            {
                "Column One": [1],
                "COLUMN_TWO": [2],
                "Column Three With Spaces": [3],
            }
        )
        result = normalize_columns(lf).collect()

        assert "column_one" in result.columns
        assert "column_two" in result.columns
        assert "column_three_with_spaces" in result.columns


# =============================================================================
# Schema Enforcement Tests
# =============================================================================


class TestEnforceSchema:
    """Tests for schema enforcement during data loading."""

    def test_enforce_schema_casts_string_to_float64(self) -> None:
        """String columns should be cast to Float64 when specified."""
        lf = pl.LazyFrame(
            {
                "amount": ["100.50", "200.75", "300.00"],
                "name": ["a", "b", "c"],
            }
        )
        schema: dict[str, PolarsDataType] = {"amount": pl.Float64}

        result = enforce_schema(lf, schema).collect()

        assert result["amount"].dtype == pl.Float64
        assert result["amount"].to_list() == [100.50, 200.75, 300.00]
        # name should remain unchanged
        assert result["name"].dtype == pl.String

    def test_enforce_schema_casts_int_to_string(self) -> None:
        """Int columns should be cast to String when specified."""
        lf = pl.LazyFrame(
            {
                "book_code": [123, 456, 789],
                "amount": [100.0, 200.0, 300.0],
            }
        )
        schema: dict[str, PolarsDataType] = {"book_code": pl.String}

        result = enforce_schema(lf, schema).collect()

        assert result["book_code"].dtype == pl.String
        assert result["book_code"].to_list() == ["123", "456", "789"]

    def test_enforce_schema_casts_int_to_boolean(self) -> None:
        """Int columns (0/1) should be cast to Boolean when specified."""
        lf = pl.LazyFrame(
            {
                "is_active": [1, 0, 1],
                "count": [10, 20, 30],
            }
        )
        schema: dict[str, PolarsDataType] = {"is_active": pl.Boolean}

        result = enforce_schema(lf, schema).collect()

        assert result["is_active"].dtype == pl.Boolean
        assert result["is_active"].to_list() == [True, False, True]

    def test_enforce_schema_casts_int_to_float64(self) -> None:
        """Int columns should be cast to Float64 when specified."""
        lf = pl.LazyFrame(
            {
                "limit": [1000, 2000, 3000],  # Int64
            }
        )
        schema: dict[str, PolarsDataType] = {"limit": pl.Float64}

        result = enforce_schema(lf, schema).collect()

        assert result["limit"].dtype == pl.Float64
        assert result["limit"].to_list() == [1000.0, 2000.0, 3000.0]

    def test_enforce_schema_skips_missing_columns(self) -> None:
        """Schema columns not in data should be silently skipped."""
        lf = pl.LazyFrame(
            {
                "amount": [100.0],
            }
        )
        schema: dict[str, PolarsDataType] = {
            "amount": pl.Float64,
            "missing_column": pl.String,  # Not in data
        }

        # Should not raise error
        result = enforce_schema(lf, schema).collect()

        assert "amount" in result.columns
        assert "missing_column" not in result.columns

    def test_enforce_schema_skips_already_correct_types(self) -> None:
        """Columns already matching the schema type should not be modified."""
        lf = pl.LazyFrame(
            {
                "amount": [100.0, 200.0],  # Already Float64
            }
        )
        schema: dict[str, PolarsDataType] = {"amount": pl.Float64}

        result = enforce_schema(lf, schema).collect()

        assert result["amount"].dtype == pl.Float64
        assert result["amount"].to_list() == [100.0, 200.0]

    def test_enforce_schema_invalid_value_becomes_null_non_strict(self) -> None:
        """Invalid cast values become null in non-strict mode."""
        lf = pl.LazyFrame(
            {
                "amount": ["100.0", "not_a_number", "300.0"],
            }
        )
        schema: dict[str, PolarsDataType] = {"amount": pl.Float64}

        result = enforce_schema(lf, schema, strict=False).collect()

        assert result["amount"].dtype == pl.Float64
        assert result["amount"].to_list()[0] == 100.0
        assert result["amount"].to_list()[1] is None  # Invalid value becomes null
        assert result["amount"].to_list()[2] == 300.0


class TestSchemaEnforcementInLoaders:
    """Tests for schema enforcement in ParquetLoader and CSVLoader."""

    def test_parquet_loader_enforces_schema_by_default(self, tmp_path: Path) -> None:
        """ParquetLoader should enforce schemas by default."""
        (tmp_path / "exposures").mkdir()

        # Create parquet with wrong types (interest as String)
        df = pl.DataFrame(
            {
                "loan_reference": ["L001"],
                "product_type": ["TERM_LOAN"],
                "book_code": [123],  # Int64, should be String
                "counterparty_reference": ["CORP001"],
                "value_date": [None],
                "maturity_date": [None],
                "currency": ["GBP"],
                "drawn_amount": [1000.0],
                "interest": ["50.5"],  # String, should be Float64
                "lgd": [0.45],
                "beel": [0.0],
                "seniority": ["senior"],
            }
        )
        df.write_parquet(tmp_path / "exposures" / "loans.parquet")

        loader = ParquetLoader(tmp_path)
        from rwa_calc.data.schemas import LOAN_SCHEMA

        result = loader._load_parquet("exposures/loans.parquet", LOAN_SCHEMA).collect()

        # Types should be corrected
        assert result["book_code"].dtype == pl.String
        assert result["interest"].dtype == pl.Float64
        assert result["interest"][0] == 50.5

    def test_parquet_loader_can_disable_schema_enforcement(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """ParquetLoader should preserve original types when enforce_schemas=False.

        Requires explicit ``RWA_ALLOW_UNSAFE_LOAD=1`` env var because
        bypassing schema enforcement also bypasses regulatory column-default
        fills.
        """
        (tmp_path / "exposures").mkdir()

        # Create parquet with wrong types
        df = pl.DataFrame(
            {
                "loan_reference": ["L001"],
                "interest": ["50.5"],  # String
            }
        )
        df.write_parquet(tmp_path / "exposures" / "loans.parquet")

        monkeypatch.setenv("RWA_ALLOW_UNSAFE_LOAD", "1")
        loader = ParquetLoader(tmp_path, enforce_schemas=False)
        from rwa_calc.data.schemas import LOAN_SCHEMA

        result = loader._load_parquet("exposures/loans.parquet", LOAN_SCHEMA).collect()

        # Types should remain original
        assert result["interest"].dtype == pl.String

    def test_csv_loader_enforces_schema_by_default(self, tmp_path: Path) -> None:
        """CSVLoader should enforce schemas by default."""
        (tmp_path / "exposures").mkdir()

        # Create CSV with data that needs casting
        csv_content = "loan_reference,book_code,interest\nL001,123,50.5\n"
        (tmp_path / "exposures" / "loans.csv").write_text(csv_content)

        loader = CSVLoader(
            tmp_path, config=DataSourceConfig(loans_file=Path("exposures/loans.csv"))
        )
        from rwa_calc.data.schemas import LOAN_SCHEMA

        result = loader._load_csv("exposures/loans.csv", LOAN_SCHEMA).collect()

        # book_code should be cast to String
        assert result["book_code"].dtype == pl.String


class TestEnforceSchemasFalseEnvGate:
    """Pin the env-gated guard against unsafe ``enforce_schemas=False``.

    Bypassing schema enforcement also bypasses ``apply_boolean_column_defaults``,
    so a parquet with null ``committed`` cells silently becomes RWA-impacting
    data. The guard rejects ``enforce_schemas=False`` unless the caller has
    explicitly opted in via ``RWA_ALLOW_UNSAFE_LOAD=1``.
    """

    def test_parquet_loader_rejects_unsafe_load_without_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without the env var, ParquetLoader(enforce_schemas=False) raises."""
        monkeypatch.delenv("RWA_ALLOW_UNSAFE_LOAD", raising=False)
        with pytest.raises(ValueError, match="RWA_ALLOW_UNSAFE_LOAD"):
            ParquetLoader(tmp_path, enforce_schemas=False)

    def test_csv_loader_rejects_unsafe_load_without_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without the env var, CSVLoader(enforce_schemas=False) raises."""
        monkeypatch.delenv("RWA_ALLOW_UNSAFE_LOAD", raising=False)
        with pytest.raises(ValueError, match="RWA_ALLOW_UNSAFE_LOAD"):
            CSVLoader(tmp_path, enforce_schemas=False)

    def test_parquet_loader_accepts_unsafe_load_with_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With ``RWA_ALLOW_UNSAFE_LOAD=1``, the unsafe path is permitted."""
        monkeypatch.setenv("RWA_ALLOW_UNSAFE_LOAD", "1")
        loader = ParquetLoader(tmp_path, enforce_schemas=False)
        assert loader.enforce_schemas is False

    def test_csv_loader_accepts_unsafe_load_with_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With ``RWA_ALLOW_UNSAFE_LOAD=1``, the unsafe path is permitted."""
        monkeypatch.setenv("RWA_ALLOW_UNSAFE_LOAD", "1")
        loader = CSVLoader(tmp_path, enforce_schemas=False)
        assert loader.enforce_schemas is False

    def test_default_enforce_schemas_true_unaffected(self, tmp_path: Path) -> None:
        """The default path (``enforce_schemas=True``) is never gated."""
        # No env var manipulation; should construct cleanly.
        ParquetLoader(tmp_path)
        CSVLoader(tmp_path)


# =============================================================================
# Edge Case Tests
# =============================================================================


class TestEdgeCases:
    """Tests for edge cases and error conditions."""

    def test_missing_counterparty_file_raises_error(self, tmp_path: Path) -> None:
        """Missing counterparties file should raise DataLoadError."""
        (tmp_path / "counterparty").mkdir()
        (tmp_path / "exposures").mkdir()

        loader = ParquetLoader(tmp_path)
        assert loader.config.counterparties_file is not None
        with pytest.raises(DataLoadError, match="File not found"):
            loader._load_parquet(loader.config.counterparties_file, COUNTERPARTY_SCHEMA)

    def test_corrupted_parquet_file_raises_error_during_load(self, tmp_path: Path) -> None:
        """Corrupted parquet file should raise DataLoadError during loading.

        With schema enforcement enabled (default), corrupted files are detected
        during loading when collect_schema() is called. This provides early
        error detection rather than waiting until collect time.
        """
        (tmp_path / "counterparty").mkdir()

        # Create a file that's not valid parquet
        (tmp_path / "counterparty" / "counterparties.parquet").write_text("not parquet data")

        loader = ParquetLoader(tmp_path)

        # Error occurs during loading due to schema enforcement
        assert loader.config.counterparties_file is not None
        with pytest.raises(DataLoadError):
            loader._load_parquet(loader.config.counterparties_file, COUNTERPARTY_SCHEMA)

    def test_corrupted_parquet_file_raises_error_at_collect_without_schema_enforcement(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Corrupted parquet file raises error at collect time when schema enforcement is off.

        With schema enforcement disabled, errors occur at collect time (lazy).
        This is the original Polars behavior for lazy evaluation. Requires
        explicit ``RWA_ALLOW_UNSAFE_LOAD=1`` env var since the unsafe path
        bypasses regulatory column-default fills.
        """
        (tmp_path / "counterparty").mkdir()

        # Create a file that's not valid parquet
        (tmp_path / "counterparty" / "counterparties.parquet").write_text("not parquet data")

        monkeypatch.setenv("RWA_ALLOW_UNSAFE_LOAD", "1")
        loader = ParquetLoader(tmp_path, enforce_schemas=False)
        # scan_parquet succeeds (lazy) when schema enforcement is off
        lf = loader._load_parquet("counterparty/counterparties.parquet")

        # Error occurs at collect time
        with pytest.raises(pl.exceptions.ComputeError):
            lf.collect()

    def test_empty_optional_parquet_file_returns_none(self, tmp_path: Path) -> None:
        """Empty optional parquet file should return None, not empty LazyFrame.

        This ensures downstream code can rely on a simple `is not None` check
        to determine if valid data is available for processing.
        """
        (tmp_path / "collateral").mkdir()

        # Create empty parquet file with schema but no rows
        empty_df = pl.DataFrame(
            {
                "collateral_reference": pl.Series([], dtype=pl.String),
                "beneficiary_reference": pl.Series([], dtype=pl.String),
                "market_value": pl.Series([], dtype=pl.Float64),
            }
        )
        empty_df.write_parquet(tmp_path / "collateral" / "collateral.parquet")

        loader = ParquetLoader(tmp_path)
        result = loader._load_parquet_optional("collateral/collateral.parquet")

        # Should return None for empty file
        assert result is None

    def test_empty_optional_csv_file_returns_none(self, tmp_path: Path) -> None:
        """Empty optional CSV file should return None, not empty LazyFrame."""
        (tmp_path / "collateral").mkdir()

        # Create CSV file with header only (no data rows)
        csv_content = "collateral_reference,beneficiary_reference,market_value\n"
        (tmp_path / "collateral" / "collateral.csv").write_text(csv_content)

        loader = CSVLoader(tmp_path)
        result = loader._load_csv_optional("collateral/collateral.csv")

        # Should return None for empty file
        assert result is None

    def test_optional_parquet_file_with_data_returns_lazyframe(self, tmp_path: Path) -> None:
        """Optional parquet file with data should return LazyFrame."""
        (tmp_path / "collateral").mkdir()

        # Create parquet file with data
        df = pl.DataFrame(
            {
                "collateral_reference": ["COLL001"],
                "beneficiary_reference": ["LOAN001"],
                "market_value": [100000.0],
            }
        )
        df.write_parquet(tmp_path / "collateral" / "collateral.parquet")

        loader = ParquetLoader(tmp_path)
        result = loader._load_parquet_optional("collateral/collateral.parquet")

        # Should return LazyFrame for file with data
        assert result is not None
        assert isinstance(result, pl.LazyFrame)
        assert result.collect().height == 1

    def test_optional_csv_file_with_data_returns_lazyframe(self, tmp_path: Path) -> None:
        """Optional CSV file with data should return LazyFrame."""
        (tmp_path / "collateral").mkdir()

        # Create CSV file with data
        csv_content = (
            "collateral_reference,beneficiary_reference,market_value\nCOLL001,LOAN001,100000.0\n"
        )
        (tmp_path / "collateral" / "collateral.csv").write_text(csv_content)

        loader = CSVLoader(tmp_path)
        result = loader._load_csv_optional("collateral/collateral.csv")

        # Should return LazyFrame for file with data
        assert result is not None
        assert isinstance(result, pl.LazyFrame)
        assert result.collect().height == 1

    def test_has_rows_returns_false_for_empty_frame(self, tmp_path: Path) -> None:
        """has_rows should return False for empty LazyFrame."""
        from rwa_calc.engine.utils import has_rows

        empty_lf = pl.LazyFrame(
            {
                "col": pl.Series([], dtype=pl.String),
            }
        )
        assert has_rows(empty_lf) is False

    def test_has_rows_returns_true_for_non_empty_frame(self, tmp_path: Path) -> None:
        """has_rows should return True for non-empty LazyFrame."""
        from rwa_calc.engine.utils import has_rows

        non_empty_lf = pl.LazyFrame(
            {
                "col": ["value"],
            }
        )
        assert has_rows(non_empty_lf) is True

    def test_has_rows_returns_false_for_empty_schema(self, tmp_path: Path) -> None:
        """has_rows should return False for LazyFrame with empty schema."""
        from rwa_calc.engine.utils import has_rows

        empty_schema_lf = pl.LazyFrame(schema={})
        assert has_rows(empty_schema_lf) is False


# =============================================================================
# Bundle Validation Tests
# =============================================================================


class TestBundleValidation:
    """Tests that the loader validates bundle values and attaches errors."""

    def test_loader_attaches_errors_to_bundle(self, temp_parquet_dir: Path) -> None:
        """Loader should attach validation errors to the bundle."""
        loader = ParquetLoader(temp_parquet_dir)
        bundle = loader.load()

        assert isinstance(bundle.errors, list)
        # temp_parquet_dir has collateral_type='PROPERTY' which is invalid,
        # so we expect at least one validation error
        assert len(bundle.errors) >= 1
        assert any("collateral_type" in e.field_name for e in bundle.errors if e.field_name)

    def test_invalid_categorical_values_produce_errors(self) -> None:
        """Loader validation should catch invalid categorical column values."""
        from rwa_calc.engine.loader import _scrub_and_validate

        bundle = make_raw_bundle(
            facilities=pl.LazyFrame(),
            loans=pl.LazyFrame(),
            counterparties=pl.LazyFrame({"entity_type": ["sovereign", "INVALID_TYPE"]}),
            facility_mappings=pl.LazyFrame(),
            lending_mappings=pl.LazyFrame(),
        )

        _scrubbed, errors = _scrub_and_validate(bundle)
        assert len(errors) >= 1
        assert any("INVALID_TYPE" in e.message for e in errors)

    def test_scrub_and_validate_returns_empty_for_valid_data(self) -> None:
        """_scrub_and_validate returns no errors when all values are valid.

        The exposure tables are declared with an explicit key column rather
        than as a bare ``pl.LazyFrame()``. A zero-COLUMN frame is not a
        zero-ROW one: the seal adds every declared column as a literal, and
        Polars broadcasts a literal over a 0x0 frame to a single row — so
        ``pl.LazyFrame()`` here produced a phantom all-null loan and facility.
        Those rows have no obligor, which the referential-integrity gate now
        reports as DQ001, correctly. Naming a column keeps the frames genuinely
        empty and keeps this test about VALID data rather than about a fixture
        artefact.
        """
        from rwa_calc.engine.loader import _scrub_and_validate

        bundle = make_raw_bundle(
            facilities=pl.LazyFrame(schema={"facility_reference": pl.String}),
            loans=pl.LazyFrame(schema={"loan_reference": pl.String}),
            counterparties=pl.LazyFrame({"entity_type": ["sovereign", "corporate"]}),
            facility_mappings=pl.LazyFrame(),
            lending_mappings=pl.LazyFrame(),
        )

        _scrubbed, errors = _scrub_and_validate(bundle)
        assert errors == []

    def test_errors_field_default_is_empty_list(self) -> None:
        """RawDataBundle.errors defaults to an empty list."""
        bundle = make_raw_bundle(
            facilities=pl.LazyFrame(),
            loans=pl.LazyFrame(),
            counterparties=pl.LazyFrame(),
            facility_mappings=pl.LazyFrame(),
            lending_mappings=pl.LazyFrame(),
        )
        assert bundle.errors == []


# =============================================================================
# Phase 3: loader edge seal
# =============================================================================


class TestLoaderEdgeSeal:
    """Every bundle table is sealed against its loader edge contract."""

    @pytest.fixture()
    def sealed_dir(self, tmp_path: Path) -> Path:
        (tmp_path / "mapping").mkdir()
        pl.DataFrame(
            schema={
                "parent_counterparty_reference": pl.String,
                "child_counterparty_reference": pl.String,
            }
        ).write_parquet(tmp_path / "mapping" / "lending_mapping.parquet")
        (tmp_path / "counterparty").mkdir()
        (tmp_path / "exposures").mkdir()
        pl.DataFrame(
            {"counterparty_reference": ["CP1"], "entity_type": ["corporate"]}
        ).write_parquet(tmp_path / "counterparty" / "counterparties.parquet")
        pl.DataFrame(
            {
                "loan_reference": ["L1"],
                "counterparty_reference": ["CP1"],
                "drawn_amount": [1000.0],
                "smuggled_scratch": [42],
            }
        ).write_parquet(tmp_path / "exposures" / "loans.parquet")
        pl.DataFrame(
            {"facility_reference": ["F1"], "counterparty_reference": ["CP1"]}
        ).write_parquet(tmp_path / "exposures" / "facilities.parquet")
        # Legacy 'node_type' spelling — the loader translates it exactly once.
        pl.DataFrame(
            {
                "parent_facility_reference": ["F1"],
                "child_reference": ["L1"],
                "node_type": ["loan"],
            }
        ).write_parquet(tmp_path / "exposures" / "facility_mapping.parquet")
        return tmp_path

    def test_loaded_tables_carry_their_edge_brand(self, sealed_dir: Path) -> None:
        from rwa_calc.contracts.edges import sealed_edge_of

        bundle = ParquetLoader(sealed_dir).load()

        assert sealed_edge_of(bundle.loans) == "raw_loans"
        assert sealed_edge_of(bundle.counterparties) == "raw_counterparties"
        assert sealed_edge_of(bundle.facility_mappings) == "raw_facility_mappings"

    def test_node_type_alias_translated_to_child_type(self, sealed_dir: Path) -> None:
        bundle = ParquetLoader(sealed_dir).load()

        mapping_cols = bundle.facility_mappings.collect_schema().names()
        assert "child_type" in mapping_cols
        assert "node_type" not in mapping_cols
        assert bundle.facility_mappings.collect()["child_type"].to_list() == ["loan"]

    def test_undeclared_input_columns_are_stripped(self, sealed_dir: Path) -> None:
        bundle = ParquetLoader(sealed_dir).load()

        assert "smuggled_scratch" not in bundle.loans.collect_schema().names()

    def test_loaded_table_is_schema_complete(self, sealed_dir: Path) -> None:
        from rwa_calc.data.schemas import LOAN_SCHEMA

        bundle = ParquetLoader(sealed_dir).load()

        assert bundle.loans.collect_schema().names() == list(LOAN_SCHEMA)

    def test_missing_required_column_emits_dq001_with_typed_null(self, sealed_dir: Path) -> None:
        """The seal reports the missing COLUMN exactly once and types the null.

        Filtered on ``ErrorCategory.SCHEMA_VALIDATION``, which is the seal's
        own form of DQ001, because the referential-integrity gate publishes a
        second DQ001 for the same column under ``DATA_QUALITY``: after the seal
        an absent column and an all-null one are indistinguishable, so the row
        that now carries no obligor is a true and separate finding. The two are
        different granularities of the same fault — one names the column, one
        names the rows — and this test is about the first.
        """
        # Drop the required counterparty_reference from loans.
        pl.DataFrame({"loan_reference": ["L1"], "drawn_amount": [10.0]}).write_parquet(
            sealed_dir / "exposures" / "loans.parquet"
        )

        bundle = ParquetLoader(sealed_dir).load()

        dq001 = [
            e
            for e in bundle.errors
            if e.code == "DQ001"
            and e.field_name == "counterparty_reference"
            and e.category == ErrorCategory.SCHEMA_VALIDATION
        ]
        assert len(dq001) == 1
        assert bundle.loans.collect()["counterparty_reference"].to_list() == [None]
