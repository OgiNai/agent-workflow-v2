- planner will be deterministic in the beginning and become an LLM agent at later stage. When   that happens instructions to agents within the retry loop will be tailored

---

- Externally accessible failure information is sanitized. API responses and persisted workflow/step traces expose only controlled, application-generated failure descriptions. Raw exception messages and tracebacks remain internal to logging and telemetry.

  This prevents accidental disclosure of internal infrastructure details, filesystem paths, database/provider information, credentials, or user-controlled data through externally accessible workflow state.

  Failure information follows this boundary:

                      ┌── logs ──────────────── raw exception + traceback
  Exception ──────────┤
                      ├── telemetry ────────── exception event/details
                      │
                      └── API / persisted ──── sanitized failure description

  Raw exception details must not be included in ReviewResponse, WorkflowRun summaries, or WorkflowStepTrace details. Safe, application-generated descriptions such as "Agent execution failed." may be exposed.

---

- A workflow failure at any retry round must persist all successfully completed steps from previous rounds and the current round's failed step before returning the failed workflow state.

---

# Automated Test Suite Independence:

The standard automated test suite must be deterministic and runnable without external LLM access. Workflow and API tests use dependency injection and mocks to isolate external LLM/provider dependencies while exercising the application's real workflow, persistence, and API boundaries.

LLM-dependent acceptance or smoke tests, if introduced later, are separate from the standard test suite and are not required for normal CI/test-suite execution.

---

# Environment Configuration

APP_ENV identifies the runtime environment as one of development, test, or production.

The application uses the same configuration models across all environments. Environment-specific behavior is controlled by supplying different configuration values rather than maintaining separate development, test, and production settings classes.

---

# Generated-code execution security boundary

Generated Python code is currently executed in a temporary working directory with timeout control, but without OS/container-level sandboxing. Therefore generated-code execution must be treated as untrusted code execution and is not considered securely isolated from the application host. Strong isolation is a future deployment/execution-boundary concern.

---

# GitHub Integration Boundary

GitHub is treated as an external infrastructure adapter and is intentionally kept separate from the core workflow and application/domain logic. `CodeWorkflow` must remain independent of GitHub-specific concepts. The initial GitHub integration processes supported changed files as independent workflow inputs. Each supported file can therefore have its own `workflow_run_id`, persistence history, evaluation, and failure boundary. Unsupported file types are filtered by the GitHub integration and are not treated as workflow failures. 

ReviewRequest is composed by content of changed file as code field and the cnanges (PR/diff) in the review_context field containing an application-level context model. Context models contain external or task-specific information required to perform specific operation and must remain independent of external provider types. 

GitHub authentication and credentials remain inside the integration/infrastructure boundary and must never be passed into `CodeWorkflow` or persisted as workflow data.

---

# PRContext is PR-level context

A GitHub pull request may produce multiple independent ReviewRequest instances and corresponding workflow runs—one for each supported changed file. Each ReviewRequest contains the complete current contents of its target file in code, while its review_context references the PR-level PRContext. PRContext represents the context of an entire pull request, not the context of an individual changed file.

PRContext should contain the representation required by the PR-review task. A separate application-level changed-file model should only be introduced when the application representation differs meaningfully from the provider representation.

PRContext contains pull-request metadata and the complete changed-file manifest, including metadata and diffs for all changed files. This allows Reviewer and Security Auditor agents processing one target file to reason about related changes elsewhere in the same pull request without making CodeWorkflow GitHub-aware.

---

Findings carry optional application-level source locations. GitHub-specific comment coordinates are derived by the GitHub integration. Findings that cannot be mapped to a changed line are preserved and surfaced through the PR-level review summary rather than discarded or attached to an arbitrary line.

---


### Benchmark Regression Validation

- **Opt-in execution:** The live LLM benchmark runs only for pull requests carrying the `run-benchmark` label. Adding the label triggers execution; subsequent commits rerun it while the label remains. Removing the label prevents future runs.
- **CI separation:** Standard CI runs deterministic tests and benchmark infrastructure tests independently of the live LLM benchmark. The live benchmark is never part of the default test suite.
- **Baseline compatibility:** Before making any LLM calls, validate that the candidate workflow uses the same model name and prompt versions as the baseline. Also require identical benchmark case IDs and versions, and a compatible report schema. Any mismatch terminates the run.
- **Explicit baseline updates:** Model, prompt, benchmark case, or report-schema changes that affect compatibility require a deliberate baseline update.
- **Execution strategy:** Run benchmark cases sequentially to keep execution predictable and control resource usage.
- **Hard failures:** A case with `status == "failed"` or `final_decision == "retry"` fails the benchmark. Missing required metrics, incomplete reports or case results, and infrastructure/provider errors also fail the run.
- **Behavior evaluation:** Evaluate the final refactored code using case-specific, benchmark-maintained acceptance tests. Tests must cover:
  - Expected outputs: Function returns the expected result for valid input.
  - Edge cases: Handles empty, missing, or boundary values correctly.
  - Error handling: Raises the expected exception for invalid input.
  - Behavioral preservation: Existing required behavior remains unchanged after refactoring.
  - Side effects: Performs only the expected state changes or external operations.
- **Security evaluation:** Evaluate the final refactored code using case-specific, benchmark-maintained security checks. Tests must cover:
  - Remediation of the vulnerability identified in the benchmark case.
  - Security regression tests to verify that the remediation is effective and does not introduce new vulnerabilities.
- **Tests evaluation:** Evaluate the quality and usefulness of tests generated by the Test Generator.
  - Test execution: Generated tests execute successfully against the final code.
  - Required scenarios: Tests cover every explicitly required scenario.
  - Assertions: Tests contain meaningful assertions rather than merely executing functions.
  - Negative cases: Required invalid-input and error-handling scenarios are tested.
  - Regression detection: Tests detect deliberately introduced regressions.
- **Regression thresholds:** Compare candidate aggregate metrics against the baseline using configurable maximum regression thresholds with defaults. Initial thresholds:
  - Final score: `0.03`
  - Correctness: `0.03`
  - Security: `0.02`
  - Maintainability: `0.03`
  - Finding expectation match rate: `0.05`
- **Artifacts:** Retain candidate benchmark reports and baseline comparison output as GitHub Actions artifacts whenever they are available, including when regression validation fails.
- **Performance metrics:** Record token usage and execution duration for observability, but do not use them as quality regression gates initially.

---

# Production Container Image

- **Build:** Multi-stage Docker build on `python:3.12-slim`. Dependencies are installed with `uv sync --locked --no-dev` from the committed `uv.lock`; build tooling stays in the builder stage.
- **Runtime dependencies:** `pytest` and `pytest-json-report` are runtime dependencies, not dev dependencies, because the workflow's test runner executes generated tests as a pytest subprocess.
- **Non-root execution:** The application runs as a dedicated `app` user. Application source is read-only; only `/app/workspace` (workflow artifacts, `review_runs`) is writable.
- **Configuration:** All configuration and credentials are supplied through environment variables at runtime. `.env` files, local workspace artifacts, tests, benchmarks and docs are excluded from the image via `.dockerignore`. `PROJECT_PATH=/app`; the port defaults to `8080` and can be overridden with `PORT`.
- **Shutdown:** Uvicorn is started with `exec` so it receives termination signals directly and the existing FastAPI lifespan cleanup runs.

---

# Liveness, Readiness and Schema Ownership

A running process is not the same as a ready service. `/health` reports process liveness only; `/ready` verifies configuration and database connectivity. A container with invalid configuration or an unreachable database must not be reported as ready.

The application never creates or migrates the database schema on startup. Alembic migrations are a separate deployment step (Milestone 7.4).

---

# CI Toolchain and Reproducibility

- **Locked tooling:** CI tools (Ruff, Pyright) are declared in the `dev` dependency group and pinned in `uv.lock`. CI installs with `uv sync --locked`, never with ad-hoc installs.
- **Python versions:** CI tests on both Python 3.11 (the declared development version) and 3.12 (the production image version).
- **Type checking:** Pyright in `standard` mode, scoped to application code under `apps/`. Tests, Alembic migrations, benchmarks, docs and the workspace are excluded. Strict mode is not required initially.
- **Lint scope:** Ruff excludes generated workflow output (`workspace/review_runs`).
- **Type-check diagnostics are fixed at the source**, not suppressed globally or by broad exclusions. A targeted `# pyright: ignore[<rule>]` is acceptable only for a confirmed false positive (e.g. environment-loaded `BaseSettings` construction).
- **No secrets in standard CI:** The standard CI pipeline needs no LLM, database or GitHub credentials. Credentials needed by the live benchmark are stored as GitHub Actions secrets, never as repository variables or files.
- **Docker in CI:** CI builds the production image after the quality checks to verify it, but does not publish it.
- **Benchmarks run from the source checkout:** The production image deliberately excludes `benchmarks/`, so the live benchmark runs in the CI checkout, never inside the production image.

---

# Test Classification Markers

Tests are classified with pytest markers along two orthogonal axes, without moving files:

- **Test type** (every test has exactly one): `unit` for isolated components with dependencies mocked or not involved; `integration` for interactions between components, persistence, API boundaries (FastAPI `TestClient`), subprocesses or infrastructure adapters (an integration test may still mock the external service, e.g. `httpx` `MockTransport`).
- **Execution requirement** (added on top of the type): `database` for tests that need a real database connection; `subprocess` for tests that launch external processes.

Classification depends on what a test actually exercises, not on its directory or file name. A test is marked `database` only if it needs a real connection, not just because it tests database-related code. Module-level `pytestmark` is used when all tests in a module share a classification; function-level markers are used in mixed modules.

---

# Benchmark Evaluation Assets

Extends *Benchmark Regression Validation*.

- **Deterministic evaluation:** Behavior, security and test quality are evaluated with deterministic, machine-verifiable checks, not with an LLM judge.
- **Independent source of truth:** Behavior and security are verified by trusted, benchmark-owned tests that are written and maintained by developers and are independent of the workflow under evaluation. Workflow-generated tests are themselves evaluated; they are never trusted as acceptance criteria, which would make the evaluation circular. An LLM may help draft benchmark tests, but they must be reviewed, validated (failing against the original defective code where appropriate and passing against a correct reference implementation), and committed before use.
- **Test assets are Python files, not JSON:** Each case has its own folder: `benchmarks/cases/<category>/<case>/` with `<case>.json`, `test_behavior.py` and, if applicable, `test_security.py`. Filenames are fixed by convention and never taken from case JSON, so case definitions cannot point the runner at arbitrary paths. Asset files must resolve inside their case directory and must not be empty.
- **Required assets:** `test_behavior.py` is required when the case declares `expectations.behavior`, and `test_security.py` when it declares `expectations.security`. `expectations.tests` needs no trusted asset because it describes expectations for the generated tests.
- **Candidate execution contract:** The final refactored code (`ReviewResponse.final_code`) is written as `solution.py` in an isolated temporary workspace, and benchmark tests import from `solution`, the same contract as generated tests. They are executed through the existing `run_pytest_for_code()` infrastructure (subprocess isolation, timeout, structured report). No second test-execution framework is introduced and `ReviewResponse` is unchanged.
- **Behavior, not implementation:** Benchmark tests check externally observable behavior. They must not depend on implementation details such as helper functions or internal names, because several different implementations can be valid.
- **Dimension results:** Each case reports `findings`, `behavior`, `security` and `tests` separately, each as `passed`, `failed` or `not_evaluated` with structured details. A dimension that is explicitly not applicable does not fail evaluation; a missing result for a required dimension is a hard failure.
- **Separation from the application test suite:** Benchmark tests verify the workflow's output; the application test suite verifies the application. The benchmark reuses the test-execution infrastructure but keeps a separate test corpus, and application tests are not copied into it.

---

# Generated-Test Evaluation

Extends *Benchmark Evaluation Assets*.

- **Source of the generated tests:** The benchmark runner injects a `RecordingTestGeneratorAgent` into `CodeWorkflow`. It is a subclass of `TestGeneratorAgent` that keeps the most recently generated tests. The workflow calls it once per round, so after a run it holds the final round's tests, which were written against `final_code`. `ReviewResponse` and the API stay unchanged, and the benchmark does not read saved artifacts.
- **Structured scenarios:** `expectations.tests` is a list of scenarios. Each has a human-readable `description` and machine-checkable probes:
  - `calls`: required, at least one; the test must call every listed function.
  - `literal_input`: the test must contain every listed constant.
  - `string_fragments`: every listed substring must occur in some string constant of the test.
  - A scenario is covered when one single test satisfies all of its probes.
  - `negative: true` marks invalid-input scenarios (the "negative cases" criterion). It is a label in the report; the covering test must pass and contain a meaningful assertion like every other test.
- **Static, not executed:** Probes and the assertion check inspect the generated source with Python's `ast` module. Constants are collected from the test body and its decorators (so `pytest.mark.parametrize` data counts), but not from the docstring.
- **Meaningful assertion:** an `assert` that is not a bare constant or a tuple; `pytest.raises`/`pytest.warns` (as a `with` statement or a call); or a `self.assert*` call. Every test function must have at least one.
- **Checks and pass policy:** The tests dimension reports the checks `execution`, `assertions`, one `scenario: <description>` per scenario, and `regression_detection`. It passes only if every evaluated check passes. `execution` reruns the generated tests against `final_code` with the same strict mapping as trusted tests (at least one test, all passing). The dimension's `passed`/`failed`/`total` are generated-test counts, so the counts mean the same thing in every dimension.
- **Regression detection is deferred:** It is reported as a `not_evaluated` check. Detecting deliberately introduced regressions (mutation testing) is a later enhancement.
- **Known limitations:** Assertions and calls inside helper functions, and parametrize data defined at module level, are not seen. A valid test written that way can count as not covering a scenario or as lacking an assertion.

---
