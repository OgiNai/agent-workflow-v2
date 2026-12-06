"""Tests for trusted benchmark test execution and its wiring into the runner."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from apps.evals import benchmark_runner
from apps.evals.benchmark_assets import (
    BEHAVIOR_TEST_FILENAME,
    SECURITY_TEST_FILENAME,
    BenchmarkAssetError,
)
from apps.evals.benchmark_execution import (
    MAX_DETAIL_LENGTH,
    dimension_result_from_test_run,
    evaluate_trusted_tests,
)
from apps.schemas.benchmark import (
    BenchmarkCase,
    BenchmarkDimensionResult,
    BenchmarkExpectations,
)
from apps.schemas.responses import ReviewResponse
from apps.schemas.tools import TestCaseResult as CaseResult
from apps.schemas.tools import TestRunResult

CANDIDATE_CODE = "def add(a, b):\n    return a + b\n"


def make_run(**overrides: Any) -> TestRunResult:
    values: dict[str, Any] = {
        "status": "passed",
        "tests_total": 1,
        "tests_passed": 1,
        "duration_ms": 5,
        "exit_code": 0,
    }
    values.update(overrides)
    return TestRunResult(**values)


def make_case(
    *,
    behavior: list[str] | None = None,
    security: list[str] | None = None,
) -> BenchmarkCase:
    return BenchmarkCase(
        id="test-case",
        category="security",
        instruction="Review this code.",
        source_code=CANDIDATE_CODE,
        expectations=BenchmarkExpectations(
            behavior=behavior or [],
            security=security or [],
        ),
    )


def make_response(final_code: str | None = CANDIDATE_CODE) -> ReviewResponse:
    return ReviewResponse(
        workflow_run_id=uuid4(),
        status="completed",
        task_type="review_refactor",
        source_type="inline_code",
        final_decision="pass",
        summary="Completed.",
        final_code=final_code,
        rounds_executed=1,
    )


# --------------------------------------------------
# Mapping TestRunResult -> BenchmarkDimensionResult
# --------------------------------------------------


@pytest.mark.unit
def test_all_tests_passing_maps_to_passed() -> None:
    result = dimension_result_from_test_run(
        make_run(tests_total=2, tests_passed=2),
        timeout_seconds=10,
    )

    assert result == BenchmarkDimensionResult(
        status="passed", passed=2, failed=0, total=2
    )


@pytest.mark.unit
def test_zero_tests_maps_to_failed() -> None:
    result = dimension_result_from_test_run(
        make_run(tests_total=0, tests_passed=0),
        timeout_seconds=10,
    )

    assert result.status == "failed"
    assert result.total == 0
    assert "No tests were executed" in result.details[0]


@pytest.mark.unit
def test_skipped_test_maps_to_failed_without_message() -> None:
    run = make_run(
        tests_total=2,
        tests_passed=1,
        tests_skipped=1,
        tests=[
            CaseResult(nodeid="test_behavior.py::test_ok", outcome="passed"),
            CaseResult(
                nodeid="test_behavior.py::test_skip",
                outcome="skipped",
                failure_message="('/tmp/agent_review_tests_x/test_behavior.py', 7, 'Skipped')",
            ),
        ],
    )

    result = dimension_result_from_test_run(run, timeout_seconds=10)

    assert result.status == "failed"
    assert (result.passed, result.failed, result.total) == (1, 1, 2)
    assert result.details == ["test_behavior.py::test_skip: skipped"]


@pytest.mark.unit
def test_failed_test_detail_uses_pytest_error_line() -> None:
    run = make_run(
        status="failed",
        exit_code=1,
        tests_total=1,
        tests_passed=0,
        tests_failed=1,
        tests=[
            CaseResult(
                nodeid="test_behavior.py::test_f",
                outcome="failed",
                failure_message=(
                    "def test_f():\n>       assert f() == 2\n"
                    "E       AssertionError: wrong value\nE       assert 1 == 2\n\n"
                    "test_behavior.py:4: AssertionError"
                ),
            ),
        ],
    )

    result = dimension_result_from_test_run(run, timeout_seconds=10)

    assert result.status == "failed"
    assert result.details == ["test_behavior.py::test_f: AssertionError: wrong value"]


@pytest.mark.unit
def test_failure_detail_is_truncated() -> None:
    run = make_run(
        status="failed",
        exit_code=1,
        tests_passed=0,
        tests_failed=1,
        tests=[
            CaseResult(
                nodeid="test_behavior.py::test_f",
                outcome="failed",
                failure_message="E   AssertionError: " + "x" * 1000,
            ),
        ],
    )

    result = dimension_result_from_test_run(run, timeout_seconds=10)

    assert len(result.details[0]) == MAX_DETAIL_LENGTH
    assert result.details[0].endswith("...")


@pytest.mark.unit
def test_timeout_maps_to_failed_with_reason() -> None:
    result = dimension_result_from_test_run(
        make_run(status="timeout", tests_total=0, tests_passed=0, exit_code=None),
        timeout_seconds=7,
    )

    assert result.status == "failed"
    assert result.details == ["Test execution timed out after 7s."]


@pytest.mark.unit
def test_execution_error_maps_to_failed_with_reason() -> None:
    result = dimension_result_from_test_run(
        make_run(status="error", tests_total=0, tests_passed=0, exit_code=None),
        timeout_seconds=10,
    )

    assert result.status == "failed"
    assert result.details[0].startswith("Test execution error")


@pytest.mark.unit
def test_failed_status_with_all_tests_passing_still_fails() -> None:
    result = dimension_result_from_test_run(
        make_run(status="failed", exit_code=1, tests_total=1, tests_passed=1),
        timeout_seconds=10,
    )

    assert result.status == "failed"
    assert result.details == ["Test execution failed (pytest exit code 1)."]


# --------------------------------------------------
# evaluate_trusted_tests
# --------------------------------------------------


@pytest.mark.unit
@pytest.mark.anyio
async def test_dimension_without_tests_is_not_evaluated() -> None:
    result = await evaluate_trusted_tests(
        final_code=CANDIDATE_CODE,
        test_filename=BEHAVIOR_TEST_FILENAME,
        test_source=None,
    )

    assert result.status == "not_evaluated"


@pytest.mark.unit
@pytest.mark.anyio
@pytest.mark.parametrize("final_code", [None, "", "   \n"])
async def test_missing_final_code_fails_without_running_tests(
    final_code: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_if_called(*args: Any, **kwargs: Any) -> TestRunResult:
        raise AssertionError("Tests must not run without final code.")

    monkeypatch.setattr(
        "apps.evals.benchmark_execution.run_pytest_for_code",
        fail_if_called,
    )

    result = await evaluate_trusted_tests(
        final_code=final_code,
        test_filename=BEHAVIOR_TEST_FILENAME,
        test_source="def test_x():\n    pass\n",
    )

    assert result.status == "failed"
    assert result.details == ["The workflow produced no final code to test."]


@pytest.mark.integration
@pytest.mark.subprocess
@pytest.mark.anyio
async def test_trusted_tests_pass_against_correct_candidate() -> None:
    result = await evaluate_trusted_tests(
        final_code=CANDIDATE_CODE,
        test_filename=BEHAVIOR_TEST_FILENAME,
        test_source=(
            "from solution import add\n\n"
            "def test_add():\n    assert add(1, 2) == 3\n\n"
            "def test_add_negative():\n    assert add(-1, -2) == -3\n"
        ),
    )

    assert result == BenchmarkDimensionResult(
        status="passed", passed=2, failed=0, total=2
    )


@pytest.mark.integration
@pytest.mark.subprocess
@pytest.mark.anyio
async def test_trusted_tests_fail_when_candidate_lacks_imported_name() -> None:
    result = await evaluate_trusted_tests(
        final_code="def other():\n    return 1\n",
        test_filename=SECURITY_TEST_FILENAME,
        test_source="from solution import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
    )

    assert result.status == "failed"
    assert result.total == 0
    assert "No tests were executed" in result.details[-1]


@pytest.mark.integration
@pytest.mark.subprocess
@pytest.mark.anyio
async def test_trusted_tests_fail_on_candidate_timeout() -> None:
    result = await evaluate_trusted_tests(
        final_code="def add(a, b):\n    while True:\n        pass\n",
        test_filename=BEHAVIOR_TEST_FILENAME,
        test_source="from solution import add\n\ndef test_add():\n    add(1, 2)\n",
        timeout_seconds=1,
    )

    assert result.status == "failed"
    assert result.details == ["Test execution timed out after 1s."]


# --------------------------------------------------
# run_benchmark wiring
# --------------------------------------------------


class FakeWorkflow:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.calls = 0

    async def run(self, request: Any) -> ReviewResponse:
        self.calls += 1
        return make_response()


@pytest.mark.unit
@pytest.mark.anyio
async def test_run_benchmark_evaluates_behavior_and_security_separately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    async def fake_evaluate(**kwargs: Any) -> BenchmarkDimensionResult:
        calls.append(kwargs)
        if kwargs["test_source"] is None:
            return BenchmarkDimensionResult.not_evaluated()
        return BenchmarkDimensionResult(status="passed", passed=1, total=1)

    monkeypatch.setattr(benchmark_runner, "CodeWorkflow", FakeWorkflow)
    monkeypatch.setattr(benchmark_runner, "evaluate_trusted_tests", fake_evaluate)

    case = make_case(behavior=["Works."], security=["Is safe."])
    assets = {
        case.id: {
            BEHAVIOR_TEST_FILENAME: "behavior source",
            SECURITY_TEST_FILENAME: "security source",
        }
    }

    [result] = await benchmark_runner.run_benchmark([case], assets)

    assert [(c["test_filename"], c["test_source"]) for c in calls] == [
        (BEHAVIOR_TEST_FILENAME, "behavior source"),
        (SECURITY_TEST_FILENAME, "security source"),
    ]
    assert all(c["final_code"] == CANDIDATE_CODE for c in calls)
    assert result.behavior_evaluation.status == "passed"
    assert result.security_evaluation.status == "passed"


@pytest.mark.unit
@pytest.mark.anyio
async def test_run_benchmark_reports_undeclared_dimension_as_not_evaluated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_evaluate(**kwargs: Any) -> BenchmarkDimensionResult:
        if kwargs["test_source"] is None:
            return BenchmarkDimensionResult.not_evaluated()
        return BenchmarkDimensionResult(status="passed", passed=1, total=1)

    monkeypatch.setattr(benchmark_runner, "CodeWorkflow", FakeWorkflow)
    monkeypatch.setattr(benchmark_runner, "evaluate_trusted_tests", fake_evaluate)

    case = make_case(behavior=["Works."])
    assets = {case.id: {BEHAVIOR_TEST_FILENAME: "behavior source"}}

    [result] = await benchmark_runner.run_benchmark([case], assets)

    assert result.behavior_evaluation.status == "passed"
    assert result.security_evaluation.status == "not_evaluated"


@pytest.mark.unit
@pytest.mark.anyio
async def test_run_benchmark_rejects_missing_asset_before_running_workflow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workflow = FakeWorkflow()
    monkeypatch.setattr(benchmark_runner, "CodeWorkflow", lambda **_: workflow)

    case = make_case(behavior=["Works."], security=["Is safe."])
    assets = {case.id: {BEHAVIOR_TEST_FILENAME: "behavior source"}}

    with pytest.raises(BenchmarkAssetError, match=SECURITY_TEST_FILENAME):
        await benchmark_runner.run_benchmark([case], assets)

    assert workflow.calls == 0


@pytest.mark.unit
def test_build_benchmark_report_includes_dimension_results() -> None:
    case = make_case(behavior=["Works."])
    behavior = BenchmarkDimensionResult(
        status="failed",
        passed=0,
        failed=1,
        total=1,
        details=["test_behavior.py::test_f: AssertionError"],
    )
    result = benchmark_runner.BenchmarkCaseResult(
        case_id=case.id,
        case_version=case.version,
        category=case.category,
        workflow_run_id=uuid4(),
        response=make_response(),
        behavior_evaluation=behavior,
    )

    report = benchmark_runner.build_benchmark_report(
        results=[result],
        benchmark_run_id=uuid4(),
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
        cases_path=Path("benchmarks/cases"),
    )

    [case_report] = report.cases
    assert case_report.behavior_evaluation == behavior
    assert case_report.security_evaluation.status == "not_evaluated"
