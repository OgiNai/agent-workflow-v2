"""Tests for benchmark test-asset discovery."""

from pathlib import Path

import pytest

from apps.evals.benchmark_assets import (
    BEHAVIOR_TEST_FILENAME,
    SECURITY_TEST_FILENAME,
    BenchmarkAssetError,
    LoadedBenchmarkCase,
    discover_benchmark_test_assets,
    load_benchmark_case_files,
)
from apps.schemas.benchmark import BenchmarkCase, BenchmarkExpectations

pytestmark = pytest.mark.unit


def write_case(
    directory: Path,
    case_id: str = "case-1",
    behavior: list[str] | None = None,
    security: list[str] | None = None,
) -> LoadedBenchmarkCase:
    directory.mkdir(parents=True, exist_ok=True)
    case = BenchmarkCase(
        id=case_id,
        category="correctness",
        instruction="Review this code.",
        source_code="def f():\n    return 1\n",
        expectations=BenchmarkExpectations(
            behavior=behavior or [],
            security=security or [],
        ),
    )
    path = directory / "case.json"
    path.write_text(case.model_dump_json(), encoding="utf-8")
    return LoadedBenchmarkCase(case=case, path=path)


def test_load_benchmark_case_files_records_paths(tmp_path: Path) -> None:
    write_case(tmp_path / "a", case_id="a")
    write_case(tmp_path / "b", case_id="b")

    loaded = load_benchmark_case_files(tmp_path)

    assert {item.case.id: item.path for item in loaded} == {
        "a": tmp_path / "a" / "case.json",
        "b": tmp_path / "b" / "case.json",
    }


def test_load_benchmark_case_files_rejects_duplicate_ids(tmp_path: Path) -> None:
    write_case(tmp_path / "a", case_id="same")
    write_case(tmp_path / "b", case_id="same")

    with pytest.raises(ValueError, match="unique"):
        load_benchmark_case_files(tmp_path)


def test_case_without_expectations_has_no_assets(tmp_path: Path) -> None:
    item = write_case(tmp_path)

    assert discover_benchmark_test_assets([item]) == {"case-1": {}}


def test_discovers_required_assets(tmp_path: Path) -> None:
    item = write_case(tmp_path, behavior=["works"], security=["safe"])
    (tmp_path / BEHAVIOR_TEST_FILENAME).write_text("def test_b(): pass\n")
    (tmp_path / SECURITY_TEST_FILENAME).write_text("def test_s(): pass\n")

    assets = discover_benchmark_test_assets([item])

    assert assets == {
        "case-1": {
            BEHAVIOR_TEST_FILENAME: "def test_b(): pass\n",
            SECURITY_TEST_FILENAME: "def test_s(): pass\n",
        }
    }


def test_missing_asset_raises(tmp_path: Path) -> None:
    item = write_case(tmp_path, behavior=["works"])

    with pytest.raises(BenchmarkAssetError, match="requires"):
        discover_benchmark_test_assets([item])


def test_empty_asset_raises(tmp_path: Path) -> None:
    item = write_case(tmp_path, security=["safe"])
    (tmp_path / SECURITY_TEST_FILENAME).write_text("   \n")

    with pytest.raises(BenchmarkAssetError, match="empty"):
        discover_benchmark_test_assets([item])


def test_symlink_outside_case_directory_raises(tmp_path: Path) -> None:
    case_dir = tmp_path / "case"
    item = write_case(case_dir, behavior=["works"])
    outside = tmp_path / "outside.py"
    outside.write_text("def test_x(): pass\n")
    (case_dir / BEHAVIOR_TEST_FILENAME).symlink_to(outside)

    with pytest.raises(BenchmarkAssetError, match="outside"):
        discover_benchmark_test_assets([item])


def test_directory_named_like_asset_raises(tmp_path: Path) -> None:
    item = write_case(tmp_path, behavior=["works"])
    (tmp_path / BEHAVIOR_TEST_FILENAME).mkdir()

    with pytest.raises(BenchmarkAssetError, match="regular file"):
        discover_benchmark_test_assets([item])


def test_duplicate_ids_raise(tmp_path: Path) -> None:
    first = write_case(tmp_path / "a", case_id="dup")
    second = write_case(tmp_path / "b", case_id="dup")

    with pytest.raises(BenchmarkAssetError, match="unique"):
        discover_benchmark_test_assets([first, second])
