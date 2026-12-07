"""Tests for evaluation of workflow-generated tests in the benchmark."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from apps.evals import benchmark_generated_tests, benchmark_runner
from apps.evals.benchmark_generated_tests import (
    REGRESSION_DETECTION_DEFERRED,
    RecordingTestGeneratorAgent,
    analyze_generated_tests,
    evaluate_generated_tests,
    scenario_covering_test,
)
from apps.schemas.agent_outputs import TestGeneratorOutput as GeneratorOutput
from apps.schemas.benchmark import (
    BenchmarkCase,
    BenchmarkDimensionResult,
    BenchmarkExpectations,
    BenchmarkTestScenario,
)
from apps.schemas.responses import ReviewResponse
from apps.schemas.tools import TestRunResult
from apps.schemas.workflow import WorkflowStepTrace

CANDIDATE_CODE = (
    "def calculate_average(total, count):\n"
    "    if count == 0:\n"
    "        raise ValueError('count must not be zero')\n"
    "    return total / count\n"
)

GOOD_TESTS = '''\
import pytest
from solution import calculate_average


def test_positive_count():
    assert calculate_average(10, 2) == 5


@pytest.mark.parametrize("count", [0])
def test_zero_count_raises(count):
    with pytest.raises(ValueError):
        calculate_average(10, count)
'''

ZERO_SCENARIO = BenchmarkTestScenario(
    description="Covers count equal to zero.",
    calls=["calculate_average"],
    literal_input=[0],
    negative=True,
)
POSITIVE_SCENARIO = BenchmarkTestScenario(
    description="Covers a normal positive count.",
    calls=["calculate_average"],
)


def facts_by_name(source: str) -> dict[str, Any]:
    analysis = analyze_generated_tests(source)
    return {test.name: test for test in analysis.tests}


def check_by_name(result: BenchmarkDimensionResult) -> dict[str, Any]:
    return {check.name: check for check in result.checks}


# --------------------------------------------------
# Schema
# --------------------------------------------------


@pytest.mark.unit
def test_scenario_requires_at_least_one_call() -> None:
    with pytest.raises(ValidationError):
        BenchmarkTestScenario(description="No probes.", calls=[])


@pytest.mark.unit
def test_scenario_defaults() -> None:
    scenario = BenchmarkTestScenario(description="d", calls=["f"])

    assert scenario.literal_input == []
    assert scenario.string_fragments == []
    assert scenario.negative is False


@pytest.mark.unit
def test_repository_cases_declare_structured_test_scenarios() -> None:
    cases = benchmark_runner.load_benchmark_cases(Path("benchmarks/cases"))

    assert cases
    for case in cases:
        assert case.expectations.tests
        assert all(scenario.calls for scenario in case.expectations.tests)


# --------------------------------------------------
# Static analysis: test discovery and assertions
# --------------------------------------------------


@pytest.mark.unit
def test_constant_and_tuple_asserts_are_not_meaningful() -> None:
    facts = facts_by_name(
        "def test_true():\n    assert True\n\n"
        "def test_tuple():\n    x = 1\n    assert (x == 2, 'message')\n\n"
        "def test_none():\n    f()\n"
    )

    assert not facts["test_true"].has_assertion
    assert not facts["test_tuple"].has_assertion
    assert not facts["test_none"].has_assertion


@pytest.mark.unit
def test_comparison_assert_is_meaningful() -> None:
    facts = facts_by_name("def test_eq():\n    assert f(1) == 2\n")

    assert facts["test_eq"].has_assertion


@pytest.mark.unit
def test_pytest_raises_and_warns_count_as_assertions() -> None:
    facts = facts_by_name(
        "import pytest\n\n"
        "def test_with():\n    with pytest.raises(ValueError):\n        f()\n\n"
        "def test_call():\n    pytest.raises(ValueError, f)\n\n"
        "def test_warns():\n    with pytest.warns(UserWarning):\n        f()\n\n"
        "from pytest import raises\n\n"
        "def test_bare():\n    with raises(ValueError):\n        f()\n"
    )

    assert all(test.has_assertion for test in facts.values())
    assert set(facts) == {"test_with", "test_call", "test_warns", "test_bare"}


@pytest.mark.unit
def test_class_methods_and_async_tests_are_found() -> None:
    facts = facts_by_name(
        "class TestThing:\n"
        "    def test_method(self):\n        self.assertEqual(f(), 1)\n"
        "    def helper(self):\n        pass\n\n"
        "class Helper:\n    def test_ignored(self):\n        assert f()\n\n"
        "async def test_async():\n    assert await g()\n\n"
        "def helper():\n    assert f()\n"
    )

    assert set(facts) == {"TestThing::test_method", "test_async"}
    assert facts["TestThing::test_method"].has_assertion
    assert facts["test_async"].has_assertion


@pytest.mark.unit
def test_syntax_error_is_reported() -> None:
    analysis = analyze_generated_tests("def test_broken(:\n    pass\n")

    assert analysis.tests == []
    assert analysis.syntax_error is not None
    assert "line 1" in analysis.syntax_error


# --------------------------------------------------
# Static analysis: scenario probes
# --------------------------------------------------


@pytest.mark.unit
def test_name_and_attribute_calls_both_match() -> None:
    analysis = analyze_generated_tests(
        "import solution\nfrom solution import find_user\n\n"
        "def test_attribute():\n    assert solution.find_user(db, 'a')\n\n"
        "def test_name():\n    assert find_user(db, 'a')\n"
    )
    scenario = BenchmarkTestScenario(description="d", calls=["find_user"])

    assert all("find_user" in test.calls for test in analysis.tests)
    assert scenario_covering_test(scenario, analysis.tests) is not None


@pytest.mark.unit
def test_literal_input_found_in_body() -> None:
    analysis = analyze_generated_tests(
        "def test_zero():\n    assert calculate_average(10, 0) == 0\n"
    )

    covering = scenario_covering_test(ZERO_SCENARIO, analysis.tests)

    assert covering is not None
    assert covering.name == "test_zero"


@pytest.mark.unit
def test_literal_input_found_in_parametrize_data() -> None:
    analysis = analyze_generated_tests(GOOD_TESTS)

    covering = scenario_covering_test(ZERO_SCENARIO, analysis.tests)

    assert covering is not None
    assert covering.name == "test_zero_count_raises"


@pytest.mark.unit
def test_literal_input_does_not_match_boolean_or_missing_value() -> None:
    analysis = analyze_generated_tests(
        "def test_false():\n    assert calculate_average(10, False) is None\n\n"
        "def test_other():\n    assert calculate_average(10, 2) == 5\n"
    )

    assert scenario_covering_test(ZERO_SCENARIO, analysis.tests) is None


@pytest.mark.unit
def test_negative_numbers_are_collected() -> None:
    analysis = analyze_generated_tests(
        "def test_negative():\n    assert calculate_average(10, -2) == -5\n"
    )
    scenario = BenchmarkTestScenario(
        description="d",
        calls=["calculate_average"],
        literal_input=[-2],
    )

    assert scenario_covering_test(scenario, analysis.tests) is not None


@pytest.mark.unit
def test_string_fragment_matches_part_of_a_string() -> None:
    analysis = analyze_generated_tests(
        "def test_normal():\n    assert find_user(db, 'alice')\n\n"
        "def test_injection():\n    assert find_user(db, \"' OR 1=1 --\") is None\n"
    )
    scenario = BenchmarkTestScenario(
        description="d",
        calls=["find_user"],
        string_fragments=["'"],
    )

    covering = scenario_covering_test(scenario, analysis.tests)

    assert covering is not None
    assert covering.name == "test_injection"


@pytest.mark.unit
def test_docstring_does_not_satisfy_string_fragment() -> None:
    analysis = analyze_generated_tests(
        "def test_normal():\n"
        '    """Check the user\'s lookup."""\n'
        "    assert find_user(db, 'alice')\n"
    )
    scenario = BenchmarkTestScenario(
        description="d",
        calls=["find_user"],
        string_fragments=["'"],
    )

    assert scenario_covering_test(scenario, analysis.tests) is None


@pytest.mark.unit
def test_probes_split_across_tests_do_not_cover_scenario() -> None:
    analysis = analyze_generated_tests(
        "def test_calls():\n    assert calculate_average(10, 2) == 5\n\n"
        "def test_zero_elsewhere():\n    assert other(0) == 0\n"
    )

    assert scenario_covering_test(ZERO_SCENARIO, analysis.tests) is None


# --------------------------------------------------
# evaluate_generated_tests aggregation
# --------------------------------------------------


def make_run(**overrides: Any) -> TestRunResult:
    values: dict[str, Any] = {
        "status": "passed",
        "tests_total": 2,
        "tests_passed": 2,
        "duration_ms": 5,
        "exit_code": 0,
    }
    values.update(overrides)
    return TestRunResult(**values)


@pytest.fixture
def fake_pytest(monkeypatch: pytest.MonkeyPatch) -> list[TestRunResult]:
    """Replace the pytest subprocess; tests append the result to return."""
    results: list[TestRunResult] = []

    async def fake_run(*args: Any, **kwargs: Any) -> TestRunResult:
        return results[0] if results else make_run()

    monkeypatch.setattr(benchmark_generated_tests, "run_pytest_for_code", fake_run)
    return results


@pytest.mark.unit
@pytest.mark.anyio
async def test_all_checks_passing_passes_dimension(
    fake_pytest: list[TestRunResult],
) -> None:
    result = await evaluate_generated_tests(
        final_code=CANDIDATE_CODE,
        generated_tests=GOOD_TESTS,
        scenarios=[ZERO_SCENARIO, POSITIVE_SCENARIO],
    )

    checks = check_by_name(result)
    assert result.status == "passed"
    assert (result.passed, result.failed, result.total) == (2, 0, 2)
    assert result.details == []
    assert checks["execution"].status == "passed"
    assert checks["assertions"].status == "passed"
    assert checks["scenario: Covers count equal to zero."].details == [
        "[negative] Covered by test_zero_count_raises."
    ]
    assert checks["scenario: Covers a normal positive count."].status == "passed"


@pytest.mark.unit
@pytest.mark.anyio
async def test_regression_detection_is_not_evaluated(
    fake_pytest: list[TestRunResult],
) -> None:
    result = await evaluate_generated_tests(
        final_code=CANDIDATE_CODE,
        generated_tests=GOOD_TESTS,
        scenarios=[POSITIVE_SCENARIO],
    )

    check = check_by_name(result)["regression_detection"]
    assert check.status == "not_evaluated"
    assert check.details == [REGRESSION_DETECTION_DEFERRED]


@pytest.mark.unit
@pytest.mark.anyio
async def test_failing_execution_fails_dimension(
    fake_pytest: list[TestRunResult],
) -> None:
    fake_pytest.append(
        make_run(status="failed", tests_passed=1, tests_failed=1, exit_code=1)
    )

    result = await evaluate_generated_tests(
        final_code=CANDIDATE_CODE,
        generated_tests=GOOD_TESTS,
        scenarios=[POSITIVE_SCENARIO],
    )

    assert result.status == "failed"
    assert (result.passed, result.failed, result.total) == (1, 1, 2)
    assert check_by_name(result)["execution"].status == "failed"
    assert result.details[0].startswith("execution: ")


@pytest.mark.unit
@pytest.mark.anyio
async def test_missing_assertion_fails_dimension(
    fake_pytest: list[TestRunResult],
) -> None:
    tests = GOOD_TESTS + "\n\ndef test_smoke():\n    calculate_average(1, 1)\n"

    result = await evaluate_generated_tests(
        final_code=CANDIDATE_CODE,
        generated_tests=tests,
        scenarios=[POSITIVE_SCENARIO],
    )

    assert result.status == "failed"
    assert check_by_name(result)["assertions"].details == [
        "test_smoke: no meaningful assertion"
    ]
    assert result.details == ["assertions: test_smoke: no meaningful assertion"]


@pytest.mark.unit
@pytest.mark.anyio
async def test_uncovered_scenario_fails_dimension(
    fake_pytest: list[TestRunResult],
) -> None:
    tests = "from solution import calculate_average\n\n" + (
        "def test_positive():\n    assert calculate_average(10, 2) == 5\n"
    )

    result = await evaluate_generated_tests(
        final_code=CANDIDATE_CODE,
        generated_tests=tests,
        scenarios=[ZERO_SCENARIO, POSITIVE_SCENARIO],
    )

    check = check_by_name(result)["scenario: Covers count equal to zero."]
    assert result.status == "failed"
    assert check.status == "failed"
    expected_detail = (
        "[negative] Not covered: no single test calls calculate_average "
        "and uses literal input 0."
    )
    assert check.details == [expected_detail]


@pytest.mark.unit
@pytest.mark.anyio
async def test_syntax_error_fails_static_checks(
    fake_pytest: list[TestRunResult],
) -> None:
    fake_pytest.append(make_run(status="failed", tests_total=0, tests_passed=0))

    result = await evaluate_generated_tests(
        final_code=CANDIDATE_CODE,
        generated_tests="def test_broken(:\n",
        scenarios=[POSITIVE_SCENARIO],
    )

    checks = check_by_name(result)
    assert result.status == "failed"
    assert checks["assertions"].status == "failed"
    assert checks["scenario: Covers a normal positive count."].status == "failed"


@pytest.mark.unit
@pytest.mark.anyio
async def test_no_scenarios_is_not_evaluated(
    fake_pytest: list[TestRunResult],
) -> None:
    result = await evaluate_generated_tests(
        final_code=CANDIDATE_CODE,
        generated_tests=GOOD_TESTS,
        scenarios=[],
    )

    assert result.status == "not_evaluated"
    assert result.checks == []


@pytest.mark.unit
@pytest.mark.anyio
@pytest.mark.parametrize(
    ("final_code", "generated_tests", "detail"),
    [
        (None, GOOD_TESTS, "The workflow produced no final code to test."),
        ("  ", GOOD_TESTS, "The workflow produced no final code to test."),
        (CANDIDATE_CODE, None, "The workflow produced no generated tests."),
        (CANDIDATE_CODE, "\n", "The workflow produced no generated tests."),
    ],
)
async def test_missing_inputs_fail_without_running_pytest(
    monkeypatch: pytest.MonkeyPatch,
    final_code: str | None,
    generated_tests: str | None,
    detail: str,
) -> None:
    async def fail_if_called(*args: Any, **kwargs: Any) -> TestRunResult:
        raise AssertionError("pytest must not run")

    monkeypatch.setattr(
        benchmark_generated_tests, "run_pytest_for_code", fail_if_called
    )

    result = await evaluate_generated_tests(
        final_code=final_code,
        generated_tests=generated_tests,
        scenarios=[POSITIVE_SCENARIO],
    )

    assert result.status == "failed"
    assert result.details == [detail]


# --------------------------------------------------
# Recording test generator
# --------------------------------------------------


@pytest.mark.unit
@pytest.mark.anyio
async def test_recorder_keeps_last_generated_tests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = RecordingTestGeneratorAgent()
    outputs = iter(["def test_round_1(): ...", "def test_round_2(): ..."])

    async def fake_run_structured(**kwargs: Any) -> tuple[GeneratorOutput, int]:
        return GeneratorOutput(tests=next(outputs)), 7

    monkeypatch.setattr(recorder, "_run_structured", fake_run_structured)

    assert recorder.last_tests is None

    await recorder.run(instruction="i", code="c")
    output, latency = await recorder.run(instruction="i", code="c")

    assert output.tests == "def test_round_2(): ..."
    assert latency == 7
    assert recorder.last_tests == "def test_round_2(): ..."

    recorder.reset()

    assert recorder.last_tests is None


# --------------------------------------------------
# Runner wiring
# --------------------------------------------------


def make_response(steps: list[WorkflowStepTrace] | None = None) -> ReviewResponse:
    return ReviewResponse(
        workflow_run_id=uuid4(),
        status="completed",
        task_type="review_refactor",
        source_type="inline_code",
        final_decision="pass",
        summary="Completed.",
        final_code=CANDIDATE_CODE,
        rounds_executed=1,
        steps=steps or [],
    )


@pytest.mark.unit
@pytest.mark.anyio
async def test_run_benchmark_evaluates_recorded_generated_tests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded_generators: list[Any] = []
    evaluate_calls: list[dict[str, Any]] = []

    class FakeWorkflow:
        def __init__(self, *, config: Any, test_generator: Any) -> None:
            self.test_generator = test_generator
            recorded_generators.append(test_generator)
            self.calls = 0

        async def run(self, request: Any) -> ReviewResponse:
            self.calls += 1
            # Only the first case "generates" tests; reset must clear them.
            if self.calls == 1:
                self.test_generator.last_tests = GOOD_TESTS
            return make_response()

    async def fake_evaluate(**kwargs: Any) -> BenchmarkDimensionResult:
        evaluate_calls.append(kwargs)
        return BenchmarkDimensionResult(status="passed", passed=2, total=2)

    monkeypatch.setattr(benchmark_runner, "CodeWorkflow", FakeWorkflow)
    monkeypatch.setattr(benchmark_runner, "evaluate_generated_tests", fake_evaluate)

    cases = [
        BenchmarkCase(
            id=f"case-{index}",
            category="correctness",
            instruction="Review.",
            source_code=CANDIDATE_CODE,
            expectations=BenchmarkExpectations(tests=[POSITIVE_SCENARIO]),
        )
        for index in (1, 2)
    ]

    results = await benchmark_runner.run_benchmark(cases, {})

    assert len(recorded_generators) == 1
    assert isinstance(recorded_generators[0], RecordingTestGeneratorAgent)
    assert [call["generated_tests"] for call in evaluate_calls] == [GOOD_TESTS, None]
    assert evaluate_calls[0]["final_code"] == CANDIDATE_CODE
    assert evaluate_calls[0]["scenarios"] == [POSITIVE_SCENARIO]
    assert all(result.tests_evaluation.status == "passed" for result in results)


@pytest.mark.unit
def test_build_benchmark_report_copies_tests_evaluation_and_last_test_run() -> None:
    steps = [
        WorkflowStepTrace(
            step_name="test_runner",
            step_type="tool",
            status="failed",
            round_number=round_number,
            metadata={"round": round_number},
        )
        for round_number in (1, 2)
    ]
    tests_evaluation = BenchmarkDimensionResult(status="failed", details=["x"])
    result = benchmark_runner.BenchmarkCaseResult(
        case_id="case",
        case_version="1",
        category="correctness",
        workflow_run_id=uuid4(),
        response=make_response(steps),
        tests_evaluation=tests_evaluation,
    )

    report = benchmark_runner.build_benchmark_report(
        results=[result],
        benchmark_run_id=uuid4(),
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
        cases_path=Path("benchmarks/cases"),
    )

    case_report = report.cases[0]
    assert case_report.tests_evaluation == tests_evaluation
    assert case_report.test_result == {"round": 2}


# --------------------------------------------------
# Real pytest execution
# --------------------------------------------------


@pytest.mark.integration
@pytest.mark.subprocess
@pytest.mark.anyio
async def test_good_generated_tests_pass_against_candidate() -> None:
    result = await evaluate_generated_tests(
        final_code=CANDIDATE_CODE,
        generated_tests=GOOD_TESTS,
        scenarios=[ZERO_SCENARIO, POSITIVE_SCENARIO],
    )

    assert result.status == "passed"
    assert (result.passed, result.total) == (2, 2)


@pytest.mark.integration
@pytest.mark.subprocess
@pytest.mark.anyio
async def test_generated_test_failing_against_candidate_fails_execution() -> None:
    tests = GOOD_TESTS + (
        "\n\ndef test_wrong_expectation():\n"
        "    assert calculate_average(10, 2) == 4\n"
    )

    result = await evaluate_generated_tests(
        final_code=CANDIDATE_CODE,
        generated_tests=tests,
        scenarios=[POSITIVE_SCENARIO],
    )

    execution = check_by_name(result)["execution"]
    assert result.status == "failed"
    assert execution.status == "failed"
    assert (result.passed, result.failed, result.total) == (2, 1, 3)
    assert any("test_wrong_expectation" in line for line in execution.details)
