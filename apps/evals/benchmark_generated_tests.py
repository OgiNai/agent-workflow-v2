"""Deterministic evaluation of workflow-generated tests.

Generated tests are evaluated, never trusted as acceptance criteria. The
evaluation runs them against the final code and statically inspects their
source (via Python's ``ast`` module, without executing it) for meaningful
assertions and for coverage of the case's required scenarios.
"""

from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TypeGuard

from apps.agents.test_generator_agent import TestGeneratorAgent
from apps.core.settings import LLMSettings
from apps.evals.benchmark_execution import (
    BENCHMARK_TEST_TIMEOUT_SECONDS,
    dimension_result_from_test_run,
    truncate_detail,
)
from apps.schemas.agent_outputs import TestGeneratorOutput
from apps.schemas.benchmark import (
    BenchmarkCheckResult,
    BenchmarkDimensionResult,
    BenchmarkTestScenario,
)
from apps.tools.test_runner import run_pytest_for_code

ConstantValue = str | int | float | bool | None

ASSERTION_HELPERS = frozenset({"raises", "warns"})
REGRESSION_DETECTION_DEFERRED = (
    "Deferred: regression detection (mutation testing) is a later enhancement."
)


class RecordingTestGeneratorAgent(TestGeneratorAgent):
    """Test generator that keeps the tests it generated most recently.

    The workflow calls the generator once per round, so after a run
    ``last_tests`` holds the final round's tests, which were written against
    the workflow's final code.
    """

    def __init__(self) -> None:
        super().__init__()
        self.last_tests: str | None = None

    def reset(self) -> None:
        """Forget recorded tests before running the next benchmark case."""
        self.last_tests = None

    async def run(
        self,
        *,
        instruction: str,
        code: str,
        llm_settings: LLMSettings | None = None,
    ) -> tuple[TestGeneratorOutput, int]:
        output, latency_ms = await super().run(
            instruction=instruction,
            code=code,
            llm_settings=llm_settings,
        )
        self.last_tests = output.tests
        return output, latency_ms


@dataclass(frozen=True)
class GeneratedTestFacts:
    """Statically extracted facts about one generated test function."""

    name: str
    calls: frozenset[str]
    constants: tuple[ConstantValue, ...]
    has_assertion: bool

    @property
    def strings(self) -> tuple[str, ...]:
        return tuple(value for value in self.constants if isinstance(value, str))


@dataclass(frozen=True)
class GeneratedTestAnalysis:
    """Static analysis result for a generated test module."""

    tests: list[GeneratedTestFacts] = field(default_factory=list)
    syntax_error: str | None = None


def analyze_generated_tests(source: str) -> GeneratedTestAnalysis:
    """Parse a generated test module and extract facts about each test.

    Test functions are module-level ``test*`` functions and ``test*`` methods
    of ``Test*`` classes. Nothing is executed.
    """
    try:
        module = ast.parse(source)
    except SyntaxError as exc:
        return GeneratedTestAnalysis(
            syntax_error=f"Generated tests are not valid Python (line {exc.lineno})."
        )

    tests: list[GeneratedTestFacts] = []

    for node in module.body:
        if _is_test_function(node):
            tests.append(_test_facts(node, node.name))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for member in node.body:
                if _is_test_function(member):
                    tests.append(_test_facts(member, f"{node.name}::{member.name}"))

    return GeneratedTestAnalysis(tests=tests)


def scenario_covering_test(
    scenario: BenchmarkTestScenario,
    tests: Sequence[GeneratedTestFacts],
) -> GeneratedTestFacts | None:
    """Return the first test satisfying every probe of the scenario."""
    for test in tests:
        if not all(call in test.calls for call in scenario.calls):
            continue
        if not all(
            any(_same_constant(expected, actual) for actual in test.constants)
            for expected in scenario.literal_input
        ):
            continue
        if not all(
            any(fragment in text for text in test.strings)
            for fragment in scenario.string_fragments
        ):
            continue
        return test
    return None


async def evaluate_generated_tests(
    *,
    final_code: str | None,
    generated_tests: str | None,
    scenarios: Sequence[BenchmarkTestScenario],
    timeout_seconds: int = BENCHMARK_TEST_TIMEOUT_SECONDS,
) -> BenchmarkDimensionResult:
    """Evaluate the workflow-generated tests for one benchmark case.

    The dimension passes only when every evaluated check passes: the tests
    run and all pass against the final code, every test has a meaningful
    assertion, and every scenario is covered. Regression detection is
    reported as ``not_evaluated``.

    Exceptions raised by the test runner propagate and abort the benchmark run.
    """
    if not scenarios:
        return BenchmarkDimensionResult.not_evaluated(
            "The case declares no expectations for this dimension."
        )

    if final_code is None or not final_code.strip():
        return BenchmarkDimensionResult(
            status="failed",
            details=["The workflow produced no final code to test."],
        )

    if generated_tests is None or not generated_tests.strip():
        return BenchmarkDimensionResult(
            status="failed",
            details=["The workflow produced no generated tests."],
        )

    test_run = await run_pytest_for_code(
        final_code,
        generated_tests,
        timeout_seconds=timeout_seconds,
    )
    execution = dimension_result_from_test_run(
        test_run,
        timeout_seconds=timeout_seconds,
    )
    analysis = analyze_generated_tests(generated_tests)

    checks = [
        BenchmarkCheckResult(
            name="execution",
            status=execution.status,
            details=execution.details,
        ),
        _assertions_check(analysis),
        *(_scenario_check(scenario, analysis) for scenario in scenarios),
        BenchmarkCheckResult(
            name="regression_detection",
            status="not_evaluated",
            details=[REGRESSION_DETECTION_DEFERRED],
        ),
    ]

    failed_checks = [check for check in checks if check.status == "failed"]

    return BenchmarkDimensionResult(
        status="failed" if failed_checks else "passed",
        passed=execution.passed,
        failed=execution.failed,
        total=execution.total,
        details=[
            truncate_detail(
                f"{check.name}: {check.details[0]}"
                if check.details
                else f"{check.name}: failed"
            )
            for check in failed_checks
        ],
        checks=checks,
    )


def _assertions_check(analysis: GeneratedTestAnalysis) -> BenchmarkCheckResult:
    if analysis.syntax_error is not None:
        return BenchmarkCheckResult(
            name="assertions",
            status="failed",
            details=[analysis.syntax_error],
        )

    if not analysis.tests:
        return BenchmarkCheckResult(
            name="assertions",
            status="failed",
            details=["No test functions were found in the generated tests."],
        )

    missing = [test.name for test in analysis.tests if not test.has_assertion]
    if missing:
        return BenchmarkCheckResult(
            name="assertions",
            status="failed",
            details=[
                truncate_detail(f"{name}: no meaningful assertion")
                for name in missing
            ],
        )

    return BenchmarkCheckResult(name="assertions", status="passed")


def _scenario_check(
    scenario: BenchmarkTestScenario,
    analysis: GeneratedTestAnalysis,
) -> BenchmarkCheckResult:
    name = truncate_detail(f"scenario: {scenario.description}")
    prefix = "[negative] " if scenario.negative else ""

    if analysis.syntax_error is not None:
        return BenchmarkCheckResult(
            name=name,
            status="failed",
            details=[f"{prefix}{analysis.syntax_error}"],
        )

    covering_test = scenario_covering_test(scenario, analysis.tests)
    if covering_test is None:
        return BenchmarkCheckResult(
            name=name,
            status="failed",
            details=[
                truncate_detail(
                    f"{prefix}Not covered: no single test {_describe_probes(scenario)}."
                )
            ],
        )

    return BenchmarkCheckResult(
        name=name,
        status="passed",
        details=[truncate_detail(f"{prefix}Covered by {covering_test.name}.")],
    )


def _describe_probes(scenario: BenchmarkTestScenario) -> str:
    parts = [f"calls {', '.join(scenario.calls)}"]
    if scenario.literal_input:
        values = ", ".join(repr(value) for value in scenario.literal_input)
        parts.append(f"uses literal input {values}")
    if scenario.string_fragments:
        fragments = ", ".join(repr(value) for value in scenario.string_fragments)
        parts.append(f"has strings containing {fragments}")
    return " and ".join(parts)


def _is_test_function(
    node: ast.stmt,
) -> TypeGuard[ast.FunctionDef | ast.AsyncFunctionDef]:
    return isinstance(
        node, (ast.FunctionDef, ast.AsyncFunctionDef)
    ) and node.name.startswith("test")


def _test_facts(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    name: str,
) -> GeneratedTestFacts:
    docstring_node = _docstring_node(node)
    calls: set[str] = set()
    constants: list[ConstantValue] = []
    has_assertion = False

    # ast.walk includes decorators, so pytest.mark.parametrize data counts.
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            call_name = _call_name(child)
            if call_name is not None:
                calls.add(call_name)
            if _is_assertion_call(child):
                has_assertion = True
        elif isinstance(child, ast.Assert):
            if not isinstance(child.test, (ast.Constant, ast.Tuple)):
                has_assertion = True
        elif isinstance(child, ast.Constant):
            value = child.value
            if child is not docstring_node and (
                value is None or isinstance(value, (str, int, float, bool))
            ):
                constants.append(value)
        elif (
            isinstance(child, ast.UnaryOp)
            and isinstance(child.op, ast.USub)
            and isinstance(child.operand, ast.Constant)
            and isinstance(child.operand.value, (int, float))
            and not isinstance(child.operand.value, bool)
        ):
            constants.append(-child.operand.value)

    return GeneratedTestFacts(
        name=name,
        calls=frozenset(calls),
        constants=tuple(constants),
        has_assertion=has_assertion,
    )


def _docstring_node(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> ast.Constant | None:
    if not node.body:
        return None
    first = node.body[0]
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    ):
        return first.value
    return None


def _call_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _is_assertion_call(call: ast.Call) -> bool:
    """Return whether a call asserts: ``pytest.raises``/``warns`` or ``self.assert*``."""
    func = call.func

    if isinstance(func, ast.Name):
        return func.id in ASSERTION_HELPERS

    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        if func.value.id == "pytest" and func.attr in ASSERTION_HELPERS:
            return True
        if func.value.id == "self" and func.attr.startswith("assert"):
            return True

    return False


def _same_constant(expected: ConstantValue, actual: ConstantValue) -> bool:
    """Compare constants without treating booleans as integers.

    ``0`` and ``0.0`` match, but ``0`` and ``False`` do not.
    """
    if isinstance(expected, bool) or isinstance(actual, bool):
        return type(expected) is type(actual) and expected == actual
    if expected is None or actual is None:
        return expected is actual
    if isinstance(expected, str) or isinstance(actual, str):
        return type(expected) is type(actual) and expected == actual
    return expected == actual
