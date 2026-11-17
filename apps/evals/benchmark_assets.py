"""Discovery and validation of trusted benchmark test assets."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from apps.schemas.benchmark import BenchmarkCase

BEHAVIOR_TEST_FILENAME = "test_behavior.py"
SECURITY_TEST_FILENAME = "test_security.py"


class BenchmarkAssetError(ValueError):
    """Raised when benchmark test assets are missing or invalid."""


@dataclass(frozen=True)
class LoadedBenchmarkCase:
    """A validated benchmark case together with the JSON file defining it."""

    case: BenchmarkCase
    path: Path


def load_benchmark_case_files(cases_path: Path) -> list[LoadedBenchmarkCase]:
    """Load and validate all benchmark case JSON files below a directory.

    Raises:
        FileNotFoundError: If ``cases_path`` does not exist.
        ValueError: If no case files are found or case IDs are not unique.
        pydantic.ValidationError: If a case file is invalid.
    """
    if not cases_path.exists():
        raise FileNotFoundError(
            f"Benchmark cases directory does not exist: {cases_path}"
        )

    case_files = sorted(cases_path.rglob("*.json"))

    if not case_files:
        raise ValueError(f"No benchmark case files found under: {cases_path}")

    loaded = [
        LoadedBenchmarkCase(
            case=BenchmarkCase.model_validate_json(
                case_file.read_text(encoding="utf-8")
            ),
            path=case_file,
        )
        for case_file in case_files
    ]

    case_ids = [item.case.id for item in loaded]
    if len(case_ids) != len(set(case_ids)):
        raise ValueError("Benchmark case IDs must be unique.")

    return loaded


def discover_benchmark_test_assets(
    loaded_cases: list[LoadedBenchmarkCase],
) -> dict[str, dict[str, str]]:
    """Discover trusted test files associated with each benchmark case.

    Test files must be stored beside their case JSON file. Their names are
    determined by convention rather than by paths supplied in case JSON.

    Returns:
        A mapping of benchmark case ID to test filename/source mappings.
        Cases without behavior or security expectations map to an empty dict.

    Raises:
        BenchmarkAssetError: If case IDs are duplicated, or a required test
            file is missing, empty, unreadable, or resolves outside its case
            directory.
    """
    case_ids = [item.case.id for item in loaded_cases]
    if len(case_ids) != len(set(case_ids)):
        raise BenchmarkAssetError("Benchmark case IDs must be unique.")

    assets_by_case: dict[str, dict[str, str]] = {}

    for item in loaded_cases:
        case = item.case
        required_assets: list[str] = []

        if case.expectations.behavior:
            required_assets.append(BEHAVIOR_TEST_FILENAME)

        if case.expectations.security:
            required_assets.append(SECURITY_TEST_FILENAME)

        if not required_assets:
            assets_by_case[case.id] = {}
            continue

        try:
            case_directory = item.path.parent.resolve(strict=True)
        except OSError as exc:
            raise BenchmarkAssetError(
                f"Unable to resolve directory for benchmark case "
                f"'{case.id}': {exc}"
            ) from exc

        assets_by_case[case.id] = {
            filename: _read_test_asset(case_directory, filename, item)
            for filename in required_assets
        }

    return assets_by_case


def _read_test_asset(
    case_directory: Path,
    filename: str,
    item: LoadedBenchmarkCase,
) -> str:
    """Read one required test asset, ensuring it stays inside its case directory."""
    asset_path = case_directory / filename

    try:
        resolved_asset_path = asset_path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise BenchmarkAssetError(
            f"Benchmark case '{item.case.id}' requires "
            f"'{filename}' beside '{item.path}'."
        ) from exc
    except OSError as exc:
        raise BenchmarkAssetError(
            f"Unable to resolve benchmark test asset '{asset_path}': {exc}"
        ) from exc

    if not resolved_asset_path.is_relative_to(case_directory):
        raise BenchmarkAssetError(
            f"Test asset '{asset_path}' resolves outside the case directory."
        )

    if not resolved_asset_path.is_file():
        raise BenchmarkAssetError(
            f"Benchmark test asset '{asset_path}' is not a regular file."
        )

    try:
        source = resolved_asset_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise BenchmarkAssetError(
            f"Unable to read benchmark test asset '{asset_path}': {exc}"
        ) from exc

    if not source.strip():
        raise BenchmarkAssetError(
            f"Benchmark test asset '{asset_path}' is empty."
        )

    return source
