"""Execution of trusted benchmark tests against the workflow's final code."""

from __future__ import annotations

from apps.schemas.benchmark import BenchmarkDimensionResult
from apps.schemas.tools import TestRunResult
from apps.tools.test_runner import run_pytest_for_code

BENCHMARK_TEST_TIMEOUT_SECONDS = 10
MAX_DETAIL_LENGTH = 300


async def evaluate_trusted_tests(
    *,
    final_code: str | None,
    test_filename: str,
    test_source: str | None,
    timeout_seconds: int = BENCHMARK_TEST_TIMEOUT_SECONDS,
) -> BenchmarkDimensionResult:
    """Run one dimension's trusted tests against the final code.

    ``test_source`` is ``None`` when the case declares no expectations for the
    dimension; the dimension is then not applicable and reported as
    ``not_evaluated``.

    Exceptions raised by the test runner propagate and abort the benchmark run.
    """
    if test_source is None:
        return BenchmarkDimensionResult.not_evaluated(
            "The case declares no expectations for this dimension."
        )

    if final_code is None or not final_code.strip():
        return BenchmarkDimensionResult(
            status="failed",
            details=["The workflow produced no final code to test."],
        )

    test_run = await run_pytest_for_code(
        final_code,
        {test_filename: test_source},
        timeout_seconds=timeout_seconds,
    )

    return dimension_result_from_test_run(
        test_run,
        timeout_seconds=timeout_seconds,
    )


def dimension_result_from_test_run(
    test_run: TestRunResult,
    *,
    timeout_seconds: int,
) -> BenchmarkDimensionResult:
    """Map a trusted-test run onto a benchmark dimension result.

    The dimension passes only when the run passed, at least one test ran and
    every test passed. Anything else (failures, skips, collection errors,
    timeouts, execution errors) is a failure.
    """
    total = test_run.tests_total
    passed = test_run.tests_passed

    if test_run.status == "passed" and total > 0 and passed == total:
        return BenchmarkDimensionResult(
            status="passed",
            passed=passed,
            failed=0,
            total=total,
        )

    return BenchmarkDimensionResult(
        status="failed",
        passed=passed,
        failed=total - passed,
        total=total,
        details=_failure_details(test_run, timeout_seconds=timeout_seconds),
    )


def _failure_details(
    test_run: TestRunResult,
    *,
    timeout_seconds: int,
) -> list[str]:
    """Build short, one-line reasons explaining why a dimension failed."""
    if test_run.status == "timeout":
        return [f"Test execution timed out after {timeout_seconds}s."]

    if test_run.status == "error":
        return [
            (
                "Test execution error: pytest could not be run or did not "
                "produce a usable report."
            )
        ]

    details: list[str] = []

    for test in test_run.tests:
        if test.outcome == "passed":
            continue

        if test.outcome == "failed":
            reason = _failure_reason(test.failure_message)
        else:
            # Skip/xfail messages can contain temporary paths; the outcome
            # alone is enough to explain why the dimension failed.
            reason = test.outcome

        details.append(truncate_detail(f"{test.nodeid}: {reason}"))

    if test_run.tests_total == 0:
        details.append(
            f"No tests were executed (pytest exit code {test_run.exit_code}); "
            "the tests may have failed to import the candidate code."
        )

    if not details:
        details.append(
            f"Test execution failed (pytest exit code {test_run.exit_code})."
        )

    return details


def _failure_reason(failure_message: str | None) -> str:
    """Extract the first pytest error line (``E   ...``) from a failure."""
    if not failure_message:
        return "failed"

    lines = [line.strip() for line in failure_message.splitlines()]

    for line in lines:
        if line.startswith("E "):
            return line.removeprefix("E").strip()

    non_empty = [line for line in lines if line]
    return non_empty[-1] if non_empty else "failed"


def truncate_detail(text: str) -> str:
    """Cap a detail line at ``MAX_DETAIL_LENGTH`` characters."""
    if len(text) <= MAX_DETAIL_LENGTH:
        return text
    return text[: MAX_DETAIL_LENGTH - 3] + "..."
