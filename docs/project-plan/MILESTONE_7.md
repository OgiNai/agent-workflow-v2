# Milestone 7 — Containerization, CI/CD and Cloud Deployment

**Goal:** Package and deploy the application as a production service using Docker, GitHub Actions and Google Cloud Run.

## 7.1 — Production Docker Image

* Create a production Dockerfile.
* Use a minimal appropriate Python image.
* Install only required runtime dependencies.
* Run as a non-root user.
* Configure environment-driven settings.
* Support graceful application shutdown.
* Verify image reproducibility where practical.

## 7.2 — Container Validation

Test the container locally for:

* Application startup.
* Health endpoint.
* Readiness endpoint.
* Database connectivity.
* LLM connectivity.
* Graceful shutdown.
* Correct filesystem/workspace behavior.
* Configuration validation.

## 7.3 — Continuous Integration

Create GitHub Actions CI covering:

```text
Pull Request / Push
        ↓
Lint
        ↓
Type Check
        ↓
Unit Tests
        ↓
Integration Tests
        ↓
Benchmark / regression checks
        ↓
Docker Build
```

* Keep CI reproducible.
* Do not expose secrets in logs.
* Fail builds on important quality regressions.

### Approved CI decisions

* **Python versions:** run CI on Python 3.11 (declared development version) and 3.12 (production Docker image).
* **Type checker:** Pyright in `standard` mode.
* **Benchmark policy:** deterministic benchmark framework tests and benchmark-case validation run on every push/PR. The live LLM benchmark never runs by default; it is opt-in per PR through the `run-benchmark` label.
* **Test classification:** split tests into unit and integration CI stages with pytest markers, without reorganizing the test directory.
* CI installs with `uv sync --locked`, runs without external LLM secrets, and builds the Docker image without publishing it.

### Steps

| Step | Action | Expected result | Status |
|---|---|---|---|
| 7.3.1 | Add development dependency group | Ruff and Pyright pinned through `uv.lock` | Done |
| 7.3.2 | Configure type checking | Reproducible type-checking command and project configuration | Done |
| 7.3.3 | Classify tests | Explicit unit and integration test execution | Done |
| 7.3.4 | Add benchmark validation | Deterministic benchmark corpus, evaluation dimensions and regression gate | In progress |
| 7.3.5 | Create GitHub Actions workflow | Automated CI on pushes and pull requests | Not started |
| 7.3.6 | Add Docker build stage | Verify production image builds after quality checks | Not started |
| 7.3.7 | Validate CI | Confirm successful execution on GitHub Actions | Not started |

### 7.3.1 — CI development tooling (done)

* Add a `[dependency-groups] dev` group with `pyright` and `ruff` in `pyproject.toml`.
* Keep `pytest` and `pytest-json-report` in the runtime dependencies, because the workflow's test runner runs pytest as a subprocess.
* Run `uv lock`, then `uv sync --locked`. Never edit `uv.lock` by hand.
* Validation: `uv sync --locked` leaves the lockfile unchanged; `uv run ruff --version` and `uv run pyright --version` both succeed (resolved: ruff 0.17.3, pyright 1.1.414).
* Follow-up: move `ipykernel` out of the production dependencies into the dev group and regenerate `uv.lock`.

### 7.3.2 — Type checking (done)

* `pyrightconfig.json`: `include: ["apps"]`, and exclude `.pytest_cache`, `.venv`, `alembic`, `benchmarks`, `docs`, `tests`, `workspace`, `**/__pycache__` and `**/node_modules`. Also set `pythonVersion: "3.11"`, `pythonPlatform: "Linux"`, `typeCheckingMode: "standard"`, `venvPath: "."` and `venv: ".venv"`.
* Ruff: add `workspace/review_runs` to `[tool.ruff] exclude` (generated workflow output).
* Fix the initial Pyright errors (16) at the source instead of suppressing them: optional token counts guarded before `span.set_attribute`, integer latency in the planner, non-null feedback rating in the response, `frozenset` constants, `model_config = SettingsConfigDict(**{**shared_config, "frozen": True})`, `AsyncGenerator[AsyncSession, None]` for the DB session dependency, explicit `WorkflowConfig` in the benchmark runner, and `Literal` narrowing (`cast`/annotations) in the GitHub client, agent outputs, pytest report and workflow trace.
* The only targeted suppression is `# pyright: ignore[reportCallIssue]` on the environment-loaded `AuthSettings()` call.
* Validation: `uv run ruff check .`, `uv run pyright` (0 errors) and `uv run pytest` all pass.

### 7.3.3 — Test classification (done)

* Register the markers in `pyproject.toml`: `unit`, `integration`, `database` and `subprocess`.
* `unit`/`integration` describe the test type; `database`/`subprocess` describe execution requirements and are added on top of the type.
* Use module-level `pytestmark` when every test in a module shares a classification, and function-level markers in mixed modules (`test_configuration_security.py`, `test_security_hardening.py`).
* `database` (module level): `test_code_workflow.py`, `test_workflow_failures.py`, `test_workflow_paths.py`, `test_unit_of_work.py`.
* `subprocess`: all of `test_test_runner.py`, plus `test_run_pytest_for_code_does_not_inherit_application_secrets` and `test_run_pytest_for_code_preserves_timeout_boundary` in `test_security_hardening.py`.
* `test_benchmark.py` / `test_benchmark_compare.py` test the benchmark framework and stay in the unit stage; they are not the live benchmark.
* Validation: 179 tests collected; `-m unit` 119 passed, `-m integration` 41 passed, `-m database` 12 passed, `-m subprocess` 9 passed; the full suite (179) passes.
* Correction (found in 7.3.4.3): 19 of the 179 tests had no type marker, because `pytestmark` was assigned twice in five modules. This is now fixed; see the 7.3.4.3 progress entry. To catch this in future, check that `uv run pytest -m "not unit and not integration" --collect-only -q` collects 0 tests.

### 7.3.4 — Benchmark validation

#### Findings from the existing implementation

* `apps/evals/benchmark_runner.py` runs JSON cases through the real `CodeWorkflow`, matches expected findings and writes a timestamped report. It needs a Gemini key, a reachable PostgreSQL database and the other required settings.
* `apps/evals/benchmark_compare.py` is informational only. It has no thresholds and never returns a failing exit code.
* There is no committed `benchmarks/baseline.json`.
* Only `expectations.findings` is evaluated; `behavior`, `security` and `tests` are declared but not evaluated.
* The production image excludes `benchmarks/`, so the benchmark runs from the CI source checkout.

#### Live benchmark trigger (PR label)

* Trigger on `pull_request` with types `labeled`, `synchronize`, `reopened` and `ready_for_review`. The benchmark job runs only if the PR has the `run-benchmark` label, so ordinary PR activity never calls the LLM.
* New PR: create it as a draft, add `run-benchmark`, then mark it ready for review (`ready_for_review` triggers the run).
* Existing PR: adding the label triggers a run (`labeled`). Each new commit (`synchronize`) reruns it while the label remains, and removing the label stops future runs.
* Use concurrency controls to avoid duplicate runs for the same PR commit.
* Store database and LLM credentials as GitHub Actions secrets.

#### Evaluation criteria (approved)

* **Behavior:** expected output, edge cases, error handling, behavioral preservation, side effects.
* **Security:** vulnerability remediation, security regression tests, static security analysis (no new findings above the configured severity threshold). Each case specifies which vulnerabilities must be remediated; the benchmark does not require every original finding to disappear.
* **Tests:** test execution, required scenarios, assertions, negative cases, regression detection. Mutation testing is a later enhancement; the first version checks execution, required scenarios and meaningful assertions.

#### Milestone 7.3.4 — Implementation plan

The implementation will extend the existing benchmark framework rather than introduce a separate runner. It will add deterministic evaluation of the workflow's final refactored code, then enforce baseline regression checks and integrate the process with GitHub Actions.

##### 1. Benchmark case structure

Associate trusted benchmark-owned tests with each case using separate Python files, not executable code embedded in JSON.

Structure (one folder per case):

```text
benchmarks/
├── cases/
│   ├── correctness/
│   │   └── division_by_zero/
│   │       ├── division_by_zero.json
│   │       └── test_behavior.py
│   ├── maintainability/
│   │   └── duplicated_logic/
│   │       ├── duplicated_logic.json
│   │       └── test_behavior.py
│   └── security/
│       ├── hardcoded_secret/
│       │   ├── hardcoded_secret.json
│       │   ├── test_behavior.py
│       │   └── test_security.py
│       └── sql_injection/
│           ├── sql_injection.json
│           ├── test_behavior.py
│           └── test_security.py
├── baseline.json
└── regression_thresholds.json
```

- Keep case metadata, source code, instructions, and expectation declarations in the case JSON.
- Use `test_behavior.py` for expected outputs, edge cases, error handling, behavioral preservation, and side effects.
- Use `test_security.py` for vulnerability remediation and security regression tests.
- A file is optional when its dimension is not applicable; required dimensions must be explicitly declared.
- Keep generated tests separate from benchmark-owned tests. Generated tests are evaluated, not trusted as acceptance criteria.

##### 2. Extend benchmark case and report schemas

- Represent the required evaluation dimensions explicitly: `findings`, `behavior`, `security`, and `tests`.
- Record each dimension as `passed`, `failed`, or `not_evaluated`, with structured details.
- Distinguish an explicitly non-applicable dimension from a missing evaluation.
- Include test counts, failures, skipped tests, and relevant execution details in the report.
- Version the report schema so baseline compatibility can be checked.

##### 3. Execute acceptance and security tests against candidate code

- Extract the final refactored code from the workflow result.
- Place it in an isolated temporary workspace.
- Make the candidate importable through a stable benchmark execution contract.
- Copy the case's trusted behavior/security tests into that workspace.
- Execute them through the existing test execution infrastructure, retaining its subprocess isolation and timeout protections.
- Capture structured results and clean up temporary files.

The tests should validate externally observable behavior rather than depend on implementation details such as internal variable names.

##### 4. Evaluate generated tests

Evaluate the workflow-generated tests separately from benchmark-owned acceptance tests:

- **Test execution:** Do generated tests execute successfully?
- **Required scenarios:** Are all case-declared scenarios covered?
- **Assertions:** Do tests contain meaningful assertions?
- **Negative cases:** Are invalid inputs and failure paths covered where required?
- **Regression detection:** Do tests detect the known defect or regression represented by the case?

The evaluator should use deterministic checks wherever possible. It must not treat merely passing generated tests as proof that the candidate implementation is correct.

##### 5. Add security analysis

- Run configured static security analysis against candidate code.
- Combine its findings with the case-specific security regression tests.
- Verify that required vulnerabilities are remediated and that no new high-severity findings are introduced.
- Report static analysis and security test results separately so failures are diagnosable.

##### 6. Implement benchmark pass/fail enforcement

The benchmark fails if any of the following occurs:

- A workflow case has `status == "failed"` or `final_decision == "retry"`.
- A required evaluation dimension fails or is missing.
- A required metric is unavailable.
- The candidate report or case results are incomplete.
- Infrastructure, database, or LLM provider execution fails.
- Any aggregate metric exceeds its configured regression threshold.

Explicitly non-applicable dimensions do not fail evaluation.

##### 7. Add baseline validation and regression comparison

Before executing any live benchmark cases:

- Validate model name and prompt versions against the baseline.
- Validate benchmark case IDs and versions.
- Validate report schema compatibility.
- Reject incompatible candidates before making LLM calls.

After execution:

- Compare candidate aggregate metrics with the baseline.
- Apply configurable maximum regression thresholds.
- Produce a structured comparison report and a readable summary.
- Keep the existing informational comparison functionality where useful, but make the CI regression check return a failing exit code when necessary.

Thresholds are maximum absolute decreases on the 0–1 metric scale (baseline `0.90` with `0.03` allows `0.87`), stored in `benchmarks/regression_thresholds.json`, loaded by default, overridable via a CLI option:

```json
{
  "max_regression": {
    "final_score": 0.03,
    "correctness": 0.03,
    "security": 0.02,
    "maintainability": 0.03,
    "finding_expectation_match_rate": 0.05
  }
}
```

The comparison report records the effective thresholds and which checks failed. Initial thresholds are not empirically calibrated; revisit them after the first successful benchmark run.

##### 8. Add configuration and tests

Add:

- `benchmarks/baseline.json`
- `benchmarks/regression_thresholds.json`
- Any schema or runner changes required for the new evaluation results.

Add deterministic tests for:
- Case discovery and test-file association.
- Candidate code extraction and temporary workspace setup.
- Behavior/security test execution and failure handling.
- Generated-test evaluation.
- Static security analysis result handling.
- Missing or incomplete metrics and reports.
- Baseline compatibility checks.
- Threshold boundaries and regression exit codes.

Use mocked workflow results for benchmark infrastructure tests; do not invoke live LLMs in the normal test suite.

##### 9. Update CI workflow

- Run the live benchmark only when the PR has the `run-benchmark` label.
- Trigger on label addition and subsequent PR updates while the label remains.
- Prevent duplicate runs for the same PR commit using concurrency controls.
- Keep standard deterministic CI independent.
- Upload candidate reports and comparison output as artifacts, including on regression failure where available.
- Fail the benchmark job when any hard-failure condition is met.

##### 10. Documentation

Update `benchmarks/README.md` and Milestone 7 documentation to explain:

- How to add a benchmark case and its trusted tests.
- How to validate benchmark tests against original and corrected implementations.
- How to configure thresholds and update the baseline.
- How to trigger the live benchmark using the PR label.
- How to interpret reports and CI failures.

#### Proposed implementation order

| Step | Scope |
|---|---|
| 7.3.4.1 | Finalize case structure and candidate execution contract |
| 7.3.4.2 | Extend benchmark schemas and report format |
| 7.3.4.3 | Implement behavior and security test execution |
| 7.3.4.4 | Implement generated-test evaluation |
| 7.3.4.5 | Integrate static security analysis |
| 7.3.4.6 | Implement hard-failure and regression enforcement |
| 7.3.4.7 | Add baseline and threshold configuration |
| 7.3.4.8 | Add deterministic tests and validate the benchmark framework |
| 7.3.4.9 | Update documentation |

**Dependency:** Before implementing 7.3.4.3, inspect the existing workflow response schema and test execution infrastructure to define the candidate code extraction and import contract.

#### Progress

* **7.3.4.1 — Candidate execution contract (done).** `ReviewResponse.final_code` is the candidate. It is written as `solution.py`, and benchmark tests import from `solution`. `run_pytest_for_code()` in `apps/tools/test_runner.py` now also accepts a mapping of several named test files, which run in one isolated pytest process; the existing single-test-string behavior is unchanged. Covered by `tests/test_test_runner.py`.
* **7.3.4.2 — Schemas (done).** `apps/schemas/benchmark.py` adds `BenchmarkDimensionStatus` (`passed` / `failed` / `not_evaluated`) and a result for each of the four dimensions. The runner still reports `not_evaluated` for all of them until the evaluators exist. Tests were added to `tests/test_benchmark.py` (no separate `test_benchmark_dimensions.py`).
* **7.3.4.3 — Test-asset discovery and behavior/security test execution (done).**
  * **Discovery:** `apps/evals/benchmark_assets.py` provides `load_benchmark_case_files` and `discover_benchmark_test_assets`, tested in `tests/test_benchmark_assets.py`.
    * `test_behavior.py` is required when the case has `expectations.behavior`, and `test_security.py` when it has `expectations.security`. `expectations.tests` needs no trusted asset.
    * Filenames are fixed by convention and never read from the case JSON.
    * Discovery rejects duplicate IDs, missing or empty assets, and symlinks that resolve outside the case directory.
    * All cases now live in per-case folders.
  * **Execution:** `apps/evals/benchmark_execution.py` provides `evaluate_trusted_tests`.
    * It runs a dimension's trusted tests against `final_code` through `run_pytest_for_code()`, with a 10s timeout (`BENCHMARK_TEST_TIMEOUT_SECONDS`).
    * Behavior and security are two separate pytest runs.
  * **Wiring:** `_main()` checks the test files before the first LLM call. `run_benchmark(cases, test_assets)` checks them again for every case before any workflow runs, then stores `behavior_evaluation` / `security_evaluation` on `BenchmarkCaseResult`. `build_benchmark_report` copies them into `BenchmarkCaseReport`.
  * **Mapping decisions** (from `TestRunResult` to `BenchmarkDimensionResult`):
    * `passed` only if the run status is `passed`, `tests_total > 0` and `tests_passed == tests_total`.
    * Everything else is `failed`: failing, skipped or xfailed tests, zero tests (e.g. the tests cannot import the candidate), `timeout` and `error`.
    * Missing or empty `final_code` is `failed` without running pytest.
    * A dimension the case does not declare is `not_evaluated`.
    * An exception raised by the test runner aborts the run.
    * Counts: `passed = tests_passed`, `failed = total − passed`, `total = tests_total`.
  * **Details are minimal:** one line per non-passing test, `nodeid: reason`.
    * The reason is pytest's first `E ...` line; skipped/xfailed tests show only their outcome, because their messages contain temp paths.
    * Each line is capped at 300 characters; timeouts, execution errors and zero-test runs get a single line naming the cause.
    * No tracebacks or stdout/stderr, and no raw `TestRunResult` in the report.
  * **Tests:** `tests/test_benchmark_execution.py` has 19 tests. The mapping and the runner changes are tested as unit tests. Three integration + subprocess tests use real pytest runs: a correct candidate, a candidate missing the imported name, and a timeout.
  * **Fixes found along the way:**
    * `testpaths = ["tests"]` in `pyproject.toml`. Without it, plain `pytest` also collected `benchmarks/cases/**/test_*.py` and failed with import errors.
    * Five modules assigned `pytestmark` twice, so `database`/`subprocess` overwrote the type marker and 21 tests had neither `unit` nor `integration`. They now use lists, e.g. `[pytest.mark.integration, pytest.mark.database]`. `test_code_workflow.py` changed from `unit` to `integration`, matching its 7.3.3 classification.
  * **Validation:** `ruff` and `pyright` report no errors. 215 tests collected, 0 without a type marker; `-m unit` 150 passed, `-m integration` 65 passed.
* **7.3.4.4 — Generated-test evaluation (done).** Full rules in `ARCHITECTURE_DECISIONS.md` → *Generated-Test Evaluation*.
  * **Getting the tests:** `RecordingTestGeneratorAgent` (`apps/evals/benchmark_generated_tests.py`) subclasses `TestGeneratorAgent` and keeps the last generated tests. `run_benchmark` injects it into `CodeWorkflow` and resets it before each case. `ReviewResponse` is unchanged.
  * **Scenarios:** `expectations.tests` is now a list of `BenchmarkTestScenario` (`description`, `calls`, `literal_input`, `string_fragments`, `negative`). All four cases were migrated; case versions stay `1` because no baseline exists yet.
  * **Evaluation:** `evaluate_generated_tests` reports the checks `execution`, `assertions`, one `scenario: <description>` per scenario, and `regression_detection`, in the new `BenchmarkDimensionResult.checks` field. The dimension passes only if every evaluated check passes. Missing final code or generated tests fail without running pytest; a case without scenarios is `not_evaluated`.
  * **Regression detection is deferred** and reported as `not_evaluated`. This reconciles plan section 4, which lists it, with the approved criteria, which defer mutation testing.
  * **Report:** `tests_evaluation` is set on `BenchmarkCaseResult` and copied into `BenchmarkCaseReport`.
  * **Fix found along the way:** `build_benchmark_report` took the *first* `test_runner` step, so in a multi-round run `test_result` did not belong to `final_code`. It now takes the last one.
  * **Tests:** `tests/test_benchmark_generated_tests.py` (unit tests for the AST analysis, probes, check aggregation, recorder and runner wiring; two integration + subprocess tests with real pytest runs).
  * **Validation:** `ruff` and `pyright` report no errors. 247 tests collected, 0 without a type marker; `-m unit` 180 passed, `-m integration` 67 passed.
* **7.3.4.5 — Static security analysis (next).**

### 7.3.5 — GitHub Actions workflow

* Create `.github/workflows/ci.yml`, triggered on push and pull request, with the stages Lint (`uv run ruff check .`), Type Check (`uv run pyright`), Unit Tests (`uv run pytest -m unit`), Integration Tests (`uv run pytest -m integration`), and Benchmark / regression checks, on a Python 3.11 + 3.12 matrix.
* Integration tests marked `database` need a configured test database (a PostgreSQL service job if needed).
* Add a guard step that fails if any test has neither `unit` nor `integration`. Otherwise the separate unit and integration stages would silently skip that test.
* Install dependencies with `uv sync --locked`. Standard jobs get no LLM, database or GitHub secrets.
* The live benchmark job follows the 7.3.4 label trigger rules.

### 7.3.6 — Docker build stage

* Build the production image after the quality checks pass. Do not push or publish it.

### 7.3.7 — CI validation

* Confirm that all jobs run successfully on GitHub Actions. Confirm that secrets do not appear in logs and that a quality regression fails the build.

## 7.4 — Database Migration Strategy

Define the production migration process using Alembic.

* Validate migrations in CI.
* Prevent application startup from silently creating schema.
* Define when migrations execute during deployment.
* Verify migration compatibility with Neon PostgreSQL.
* Document rollback considerations.

## 7.5 — Google Cloud Run Deployment

Deploy the API to Google Cloud Run.

Configure:

* Container port.
* Environment variables.
* Secrets.
* CPU/memory.
* Request timeout.
* Concurrency.
* Minimum/maximum instances as appropriate.
* Health/readiness behavior.

## 7.6 — Production Observability

Verify production telemetry:

```text
Cloud Run
   ↓
Application logs
   ↓
OpenTelemetry
   ↓
Workflow span
   ↓
Agent spans
   ↓
LLM calls
```

Ensure workflow IDs and request correlation remain available without exposing sensitive data.

## 7.7 — Deployment Validation

Perform a complete production smoke test:

* API authentication.
* Generation workflow.
* Review/refactor workflow.
* Persistence.
* Feedback.
* Evaluation.
* GitHub integration.
* Error handling.
* Telemetry.
* Graceful shutdown.

**Outcome:** The platform runs as a deployed, containerized production service with automated CI/CD.