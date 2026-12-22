# Architecture — internal code map

This document maps the internals of `apps/` at the level of classes, functions and
schemas. Every name in the diagrams exists in the code. Use it to work out where a
value comes from and which function changes it.

Contents:

1. [Workflow orchestration](#1-workflow-orchestration) — `code_workflow.py`, `input_router.py`, `unit_of_work.py`
2. [Agents, tools and the LLM client](#2-agents-tools-and-the-llm-client) — `apps/agents/`, `apps/tools/`, `apps/llm/`
3. [GitHub pull-request review](#3-github-pull-request-review) — `apps/api/github_reviews.py`, `apps/integrations/github/`
4. [Evaluation benchmark](#4-evaluation-benchmark) — `apps/evals/`

---

## 1. Workflow orchestration

**Entry points**
- `apps/api/reviews.py` → `create_review()` → `run_code_workflow(request)`, which
  builds a `WorkflowConfig` and opens the `workflow.run` OpenTelemetry span.
- `apps/integrations/github/service.py` → same `run_code_workflow`, called once per changed file.
- `apps/evals/benchmark_runner.py` → calls `CodeWorkflow(...).run(request)` **directly**,
  so it gets no `workflow.run` span and ignores `request.max_rounds`.

**Transaction model.** The whole run happens inside **one** `UnitOfWork`, which means
one `AsyncSession` and one transaction. Repository methods only `flush()`. The commit
happens once, in `UnitOfWork.__aexit__`. The `except Exception` branch in
`CodeWorkflow.run` catches the error and *returns* a failed `ReviewResponse`, so
`__aexit__` sees no exception and **commits** the `status="failed"` row. A rollback
happens only if something raises inside that `except` branch or outside the `try`.

**Two kinds of retry**

| Retry | Where | What triggers it |
|---|---|---|
| Workflow round loop | `for round_number in range(1, max_rounds + 1)` in `CodeWorkflow.run` | `EvaluatorOutput.final_decision == "retry"` (set by `determine_decision`), or a debug override from `WorkflowConfig.always_retry` / `force_retry_rounds` |
| HTTP retry | `genai.Client(http_options=HttpRetryOptions(initial_delay, attempts))` in `_get_gemini_client` | Transient Gemini API errors. The SDK retries them. A schema-validation failure is **not** retried. |

```mermaid
sequenceDiagram
    autonumber
    participant API as api/reviews.py<br/>create_review
    participant RCW as run_code_workflow
    participant CW as CodeWorkflow.run
    participant UOW as UnitOfWork<br/>(one AsyncSession)
    participant R as input_router<br/>route_input
    participant FR as safe_file_reader<br/>read_project_file
    participant RA as CodeWorkflow._run_agent<br/>+ _trace_agent
    participant AG as Agents<br/>(Planner / CodeWriter /<br/>Inspection / TestGenerator / Evaluator)
    participant TR as test_runner<br/>run_pytest_for_code
    participant EV as evals<br/>rule_based + scoring
    participant AM as _save_artifact<br/>save_artifact / write_artifact

    API->>RCW: ReviewRequest
    RCW->>RCW: WorkflowConfig(max_rounds, force_retry_rounds, always_retry)<br/>start span "workflow.run"
    RCW->>CW: CodeWorkflow(config).run(request)
    CW->>CW: workflow_run_id = uuid4()<br/>WorkflowContext(workflow_run_id, request_id)<br/>WorkflowRun(status="running", retry_count=0)
    CW->>UOW: async with UnitOfWork() as uow
    CW->>UOW: uow.workflows.create(workflow)  [add + flush]

    rect rgb(235, 242, 255)
    note over CW,FR: Input routing (deterministic, no LLM)
    CW->>R: route_input(request)
    alt request.file_path
        R->>FR: read_project_file(file_path)
        FR-->>R: ToolResult(status, output=source)
        note right of R: status=="failed" raises ValueError
    else request.code
        R->>R: _extract_markdown_code(code) or code
    else nothing
        R->>R: source_type="none", code=None
    end
    R->>R: task_type "auto" resolves to<br/>review_refactor if code else generate
    R-->>CW: RouterResult(task_type, source_type,<br/>instruction, code_available, code, source_path)
    CW->>UOW: uow.workflows.update(workflow)  [flush source_type, task_type]
    CW->>CW: traces.append(WorkflowStepTrace "input_router")
    end

    rect rgb(240, 255, 240)
    note over CW,AG: Planning (step_order=1, round 0)
    CW->>RA: _run_agent("planner", runner=partial(planner.run, router_result))
    RA->>AG: PlannerAgent.run(router_result)
    AG-->>RA: (WorkflowPlan, latency_ms)
    RA->>UOW: uow.agent_steps.create(AgentStep)  [flush]
    RA-->>CW: WorkflowPlan(requires_generation, steps)
    end

    CW->>CW: _create_initial_candidate(...)
    alt plan.requires_generation
        CW->>RA: _run_agent("code_writer.generate", exclude={"code"})
        RA->>AG: CodeWriterAgent.run(mode="generate", code=None)
        AG-->>RA: (CodeWriterOutput, latency_ms)
        RA->>UOW: uow.agent_steps.create(AgentStep)
        opt request.save_artifacts
            CW->>AM: "generated_code", round_0_generated.py
            AM->>UOW: uow.artifacts.create(Artifact)
        end
        CW->>CW: CandidateCode(origin="code_writer.generate", round_number=0)
    else review_refactor
        note right of CW: no router_result.code raises ValueError
        opt request.save_artifacts
            CW->>AM: "original_code", original.py
            AM->>UOW: uow.artifacts.create(Artifact)
        end
        CW->>CW: CandidateCode(origin="user_input", round_number=0)
    end

    loop round_number in 1..workflow_config.max_rounds
        CW->>RA: _run_agent("inspection.reviewer")
        RA->>AG: InspectionAgent.run(mode="reviewer", code, review_context)
        AG-->>RA: ReviewerOutput
        RA->>UOW: agent_steps.create(AgentStep)

        CW->>RA: _run_agent("inspection.security_auditor")
        RA->>AG: InspectionAgent.run(mode="security_auditor", code, review_context)
        AG-->>RA: SecurityAuditOutput
        RA->>UOW: agent_steps.create(AgentStep)

        note over CW: writer_mode = "refactor" if round 1 else "repair"
        CW->>RA: _run_agent("code_writer.{writer_mode}", exclude={"code"})
        RA->>AG: CodeWriterAgent.run(mode, code, review, security,<br/>evaluation=previous_evaluation)
        AG-->>RA: CodeWriterOutput(code, explanation)
        RA->>UOW: agent_steps.create(AgentStep)
        CW->>CW: candidate = CandidateCode(writer_output.code)<br/>final_code = candidate.code

        CW->>RA: _run_agent("test_generator", exclude={"tests"})
        RA->>AG: TestGeneratorAgent.run(instruction, code)
        AG-->>RA: TestGeneratorOutput(tests, coverage_notes)
        RA->>UOW: agent_steps.create(AgentStep)

        CW->>TR: run_pytest_for_code(candidate.code, tests_output.tests)
        TR-->>CW: TestRunResult(status, tests_total, tests_passed, ...)
        note right of TR: exception gives a failed trace, then re-raise<br/>(no AgentStep row for test_runner)
        CW->>CW: traces.append(WorkflowStepTrace "test_runner", step_type="tool")

        CW->>EV: calculate_rule_score(code, security)
        EV-->>CW: (rule_score, rule_notes)
        CW->>EV: calculate_execution_score(test_result)
        EV-->>CW: execution_score

        CW->>RA: _run_agent("evaluator")
        RA->>AG: EvaluatorAgent.run(review, security, test_result,<br/>rule_score, rule_notes, execution_score, round_number)
        AG-->>RA: EvaluatorOutput(final_decision, final_score, findings, ...)
        RA->>UOW: agent_steps.create(AgentStep)
        CW->>CW: final_evaluation = previous_evaluation = evaluation

        opt request.save_artifacts
            CW->>AM: _save_round_artifacts: candidate_code, generated_tests,<br/>test_report, evaluation_report
            AM->>UOW: 4 x uow.artifacts.create(Artifact)
        end

        CW->>CW: retry_override_active = always_retry or<br/>(force_retry_rounds > 0 and round below force_retry_rounds)
        alt retry_override_active
            CW->>CW: workflow_decision = "retry"<br/>trace "debug_retry_override"
        end
        alt workflow_decision in {pass, pass_with_warnings}
            note over CW: break out of loop
        else retry
            CW->>CW: trace "retry_policy" (next_round)
        end
    end

    alt success path
        CW->>CW: final_decision = evaluator decision if passing else "unresolved"<br/>status = "completed" or "completed_with_warnings"
        CW->>CW: copy scores to WorkflowRun: rule, execution, llm,<br/>security, maintainability, correctness, overall
        CW->>UOW: uow.workflows.update(workflow)  [flush]
    else any Exception in try
        CW->>CW: status="failed", final_decision="failed"<br/>trace "workflow" failed
        CW->>UOW: uow.workflows.update(workflow)  [flush]
    end
    CW->>UOW: __aexit__(no exception) runs session.commit() then close()
    CW-->>RCW: ReviewResponse(workflow_run_id, status, final_decision,<br/>final_code, evaluation, artifacts, rounds_executed, steps)
    RCW->>RCW: set span attrs, status ERROR if result.status=="failed"
    RCW-->>API: ReviewResponse
    API-->>API: status "failed" gives HTTP 500, else HTTP 202
```

**`_run_agent` / `_trace_agent` contract.** Every agent call goes through
`_run_agent(step_name, step_order, round_number, input_data, runner, exclude)`:

- `runner()` returns `(result: BaseModel, latency_ms: int)`.
- On success, `metadata = result.model_dump(exclude=exclude)`. `code` and `tests` are
  left out because they are saved as artifacts.
- `_trace_agent` reads `get_last_llm_usage()` (a `ContextVar`) and
  `PROMPT_VERSIONS[step_name]`. It appends a `WorkflowStepTrace` and writes an
  `AgentStep` row (`iteration`, `step_order`, `agent_name`, `prompt_version`,
  `input_json`, `output_json`, token counts, `status`, `error`).
- On failure, it writes an `AgentStep(status="failed")`, then re-raises. The outer
  `except` in `run()` turns this into a failed `ReviewResponse`.

---

## 2. Agents, tools and the LLM client

Every LLM agent extends `BaseAgent` and calls `BaseAgent._run_structured(...)`, which
calls `gemini_client.generate_structured(...)`. `PlannerAgent` is **deterministic** and
never calls the LLM.

`static_analyzer.py` is **not** called by any agent. It is called only by
`evals/rule_based.calculate_rule_score`, which `CodeWorkflow` calls between the test
runner and the evaluator. `test_runner.py` is called by `CodeWorkflow`, not by any
agent. The evaluator only *receives* its `TestRunResult`.

```mermaid
flowchart TB
    subgraph PLANNER["PlannerAgent.run (deterministic, no LLM)"]
        direction TB
        P_IN[/"in: RouterResult"/] --> P1{"task_type == 'generate'?"}
        P1 -- yes --> P2["steps = ['code_writer.generate', ...]"]
        P1 -- no --> P3["steps = [...] without generate"]
        P2 --> P4["append inspection.reviewer, inspection.security_auditor,<br/>code_writer.refactor_or_repair, test_generator,<br/>test_runner, evaluator"]
        P3 --> P4
        P4 --> P_OUT[/"out: (WorkflowPlan, latency_ms)<br/>requires_generation, requires_refactor=True,<br/>requires_tests=True, notes=['Deterministic planner.']"/]
    end

    subgraph INSPECT["InspectionAgent.run (mode: reviewer | security_auditor)"]
        direction TB
        I_IN[/"in: mode, instruction, code,<br/>review_context: PRContext | None"/] --> I1["schema = ReviewerOutput if reviewer<br/>else SecurityAuditOutput"]
        I1 --> I2["payload = {mode, instruction, candidate_code,<br/>review_context, requirements=INSPECTION_REQUIREMENTS}"]
        I2 --> I3(["_run_structured(INSPECTION_PROMPTS[mode],<br/>PROMPT_VERSIONS['inspection.' + mode])"])
        I3 --> I4["_normalize_findings: for each Finding<br/>id = _finding_id = 'finding_' + sha256(category|severity|description)[:16]<br/>status = 'unresolved'"]
        I4 --> I_OUT[/"out: ReviewerOutput(summary, findings, suggestions, risk_level)<br/>or SecurityAuditOutput(findings, notes)<br/>.status / .severity / .vulnerabilities are derived properties"/]
    end

    subgraph WRITER["CodeWriterAgent.run (mode: generate | refactor | repair)"]
        direction TB
        W_IN[/"in: mode, instruction, code | None,<br/>review: ReviewerOutput, security: SecurityAuditOutput,<br/>evaluation: EvaluatorOutput (previous round)"/] --> W1["payload = {mode, instruction, candidate_code,<br/>review_feedback, security_feedback, evaluation_feedback,<br/>requirements=CODE_WRITER_REQUIREMENTS}"]
        W1 --> W2(["_run_structured(CODE_WRITER_PROMPTS[mode],<br/>PROMPT_VERSIONS['code_writer.' + mode])"])
        W2 --> W_OUT[/"out: CodeWriterOutput(code, explanation,<br/>changed_behavior_warnings)"/]
    end

    subgraph TESTGEN["TestGeneratorAgent.run"]
        direction TB
        T_IN[/"in: instruction, code"/] --> T1["payload = {instruction, candidate_code,<br/>requirements=TEST_GENERATOR_REQUIREMENTS}<br/>(tests import 'from solution import ...')"]
        T1 --> T2(["_run_structured(TEST_GENERATOR_PROMPT,<br/>PROMPT_VERSIONS['test_generator'])"])
        T2 --> T_OUT[/"out: TestGeneratorOutput(tests, coverage_notes)"/]
    end

    subgraph WFGLUE["Called by CodeWorkflow between TestGenerator and Evaluator"]
        direction TB
        TR1["tools/test_runner.run_pytest_for_code(code, tests, timeout=10)"]
        TR1 --> TR2["validate test filenames (test_*.py)"]
        TR2 --> TR3["TemporaryDirectory: write solution.py + test_solution.py"]
        TR3 --> TR4["asyncio.create_subprocess_exec(python -m pytest<br/>--json-report, env=PATH only)"]
        TR4 --> TR5{"finished within timeout?"}
        TR5 -- no --> TR6["kill, then TestRunResult(status='timeout')"]
        TR5 -- yes --> TR7["_read_json_report then<br/>pytest_report.parse_pytest_json_report"]
        TR7 --> TR8[/"TestRunResult(status, tests_total/passed/failed/...,<br/>tests: list[TestCaseResult], stdout, stderr)"/]
        TR6 --> TR8
        TR8 --> ES["evals/scoring.calculate_execution_score<br/>= tests_passed / tests_total (0 if error/timeout/no tests)"]
        RS["evals/rule_based.calculate_rule_score(code, security)"] --> SA["tools/static_analyzer.find_dangerous_patterns(code)<br/>DANGEROUS_PATTERNS: eval( exec( subprocess.run( os.system( pickle.loads( ..."]
        SA --> RS2["start at 1.0, subtract: empty -0.6, patterns -0.1 each (max -0.4),<br/>security.status FAILED -0.25, markdown fences -0.1"]
        RS2 --> RS_OUT[/"(rule_score, rule_notes)"/]
    end

    subgraph EVAL["EvaluatorAgent.run"]
        direction TB
        E_IN[/"in: instruction, code, review, security,<br/>test_result: TestRunResult, rule_score, rule_notes,<br/>execution_score, round_number"/] --> E1["findings = review.findings + security.findings"]
        E1 --> E2(["_run_structured(EVALUATOR_PROMPT,<br/>PROMPT_VERSIONS['evaluator'])"])
        E2 --> E3["_normalize_findings: keep ORIGINAL findings,<br/>copy only .status from LLM by id,<br/>missing id gives 'unresolved'"]
        E3 --> E4["scoring.calculate_llm_score<br/>0.35 correctness + 0.35 security + 0.30 maintainability"]
        E4 --> E5["scoring.calculate_final_score<br/>0.25 rule + 0.45 execution + 0.30 llm"]
        E5 --> E6["decision_policy.determine_decision(final_score, test_result, findings)"]
        E6 --> E7["model_copy: overwrite rule_score, execution_score,<br/>llm_score, final_score, final_decision<br/>(LLM's own values are discarded)"]
        E7 --> E_OUT[/"out: EvaluatorOutput(final_decision, scores, findings,<br/>reasons, retry_feedback)"/]
    end

    subgraph BASE["BaseAgent._run_structured"]
        direction TB
        B1["span 'agent.{agent_name}' (llm.model, prompt.version, temperature)"]
        B1 --> B2["prompt = json.dumps(payload)"]
        B2 --> B3(["gemini_client.generate_structured(system_instruction,<br/>prompt, response_schema, llm_settings)"])
        B3 --> B4["set span llm.latency_ms + token attrs<br/>from get_last_llm_usage()"]
        B4 --> B_OUT[/"(ResponseSchemaT, latency_ms)"/]
        B3 -. "LLMError" .-> B_ERR["span.record_exception, re-raise"]
    end

    subgraph GEM["llm/gemini_client.generate_structured"]
        direction TB
        G1["_set_llm_usage(None)"] --> G2["_get_gemini_client(llm_settings)<br/>lazy singleton genai.Client with<br/>HttpRetryOptions(initial_delay, attempts)"]
        G2 --> G3["client.aio.models.generate_content(model,<br/>GenerateContentConfig(response_mime_type='application/json',<br/>response_schema))"]
        G3 -- "errors.APIError" --> G4["raise LLMGenerationError"]
        G3 --> G5["_set_llm_usage(_extract_usage(response))<br/>LLMUsage in a ContextVar"]
        G5 --> G6["response_schema.model_validate_json(response.text)"]
        G6 -- "ValidationError" --> G7["raise LLMResponseValidationError"]
        G6 --> G_OUT[/"validated Pydantic model"/]
    end

    I3 --> BASE
    W2 --> BASE
    T2 --> BASE
    E2 --> BASE
    B3 --> GEM

    T_OUT -. "tests" .-> TR1
    W_OUT -. "code" .-> TR1
    I_OUT -. "SecurityAuditOutput" .-> RS
    TR8 -. "test_result" .-> E_IN
    ES -. "execution_score" .-> E_IN
    RS_OUT -. "rule_score, rule_notes" .-> E_IN
    E_OUT -. "previous_evaluation (next round)" .-> W_IN
```

### `decision_policy.determine_decision`, first matching rule wins

```mermaid
flowchart LR
    D0["determine_decision"] --> D1{"test_result.status in<br/>failed / error / timeout?"}
    D1 -- yes --> R1["retry"]
    D1 -- no --> D2{"unresolved finding with<br/>severity HIGH or CRITICAL?"}
    D2 -- yes --> R2["retry"]
    D2 -- no --> D3{"final_score below PASS_THRESHOLD (0.60)?"}
    D3 -- yes --> R3["retry"]
    D3 -- no --> D4{"unresolved LOW or MEDIUM finding?"}
    D4 -- yes --> R4["pass_with_warnings"]
    D4 -- no --> R5["pass"]
```

### Key schemas (`apps/schemas/`)

| Schema | Fields | Produced by | Consumed by |
|---|---|---|---|
| `ReviewRequest` | `task_type` (auto / generate / review_refactor), `instruction`, `code`, `file_path`, `max_rounds`, `save_artifacts`, `review_context: PRContext` | API, `GitHubAdapter`, benchmark | `run_code_workflow`, `route_input` |
| `RouterResult` | `task_type`, `source_type` (none / inline_code / file_path), `instruction`, `code_available`, `code`, `source_path` | `route_input` | `PlannerAgent`, `CodeWorkflow` |
| `WorkflowPlan` | `task_type`, `requires_generation`, `requires_refactor`, `requires_tests`, `steps`, `notes` | `PlannerAgent` | `CodeWorkflow` (uses only `requires_generation`) |
| `CandidateCode` | `code`, `origin`, `round_number` | `CodeWorkflow` | next round |
| `Finding` | `id`, `category`, `severity` (LOW…CRITICAL), `description`, `status` (unresolved / resolved), `location: FindingLocation(line, start_line)` | `InspectionAgent` | `EvaluatorAgent`, `decision_policy`, `GitHubAdapter`, benchmark |
| `TestRunResult` | `status` (passed / failed / error / timeout), `tests_total/passed/failed/skipped/xfailed/xpassed`, `duration_ms`, `exit_code`, `tests: list[TestCaseResult]`, `stdout`, `stderr` | `run_pytest_for_code` | `scoring`, `decision_policy`, `EvaluatorAgent` |
| `EvaluatorOutput` | `final_decision`, `rule_score`, `execution_score`, `llm_score`, `security_score`, `maintainability_score`, `correctness_score`, `final_score`, `findings`, `reasons`, `retry_feedback` | `EvaluatorAgent` | `CodeWorkflow`, `CodeWriterAgent` (repair), `ReviewResponse` |
| `ReviewResponse` | `workflow_run_id`, `status`, `task_type`, `source_type`, `final_decision`, `summary`, `final_code`, `evaluation`, `artifacts`, `rounds_executed`, `steps: list[WorkflowStepTrace]` | `CodeWorkflow.run` | API, GitHub service, benchmark |

---

## 3. GitHub pull-request review

> **There is no webhook receiver in this codebase.** No module reads a GitHub webhook
> payload or checks `X-Hub-Signature`. The flow starts from a caller sending
> `POST /github/repositories/{owner}/{repository_name}/pull-requests/{pull_request_number}/review`
> with the API bearer token. The service then *pulls* the PR data from the GitHub
> REST API. A webhook handler would need to be a new endpoint that calls
> `GitHubPRReviewService.review_pull_request`.

```mermaid
sequenceDiagram
    autonumber
    actor Caller
    participant EP as api/github_reviews.py<br/>create_github_pull_request_review
    participant SEC as core/security.py<br/>verify_bearer_token
    participant CL as GitHubRESTClient<br/>(client.py)
    participant SV as GitHubPRReviewService<br/>(service.py)
    participant AD as GitHubAdapter<br/>(adapter.py)
    participant WF as run_code_workflow<br/>(code_workflow.py)
    participant GH as GitHub REST API

    Caller->>EP: POST .../pull-requests/{n}/review<br/>Authorization: Bearer token
    EP->>SEC: Depends(verify_bearer_token)
    SEC-->>EP: 403 wrong scheme / 401 bad token / ok
    note over EP: pull_request_number below 1 gives HTTP 400

    EP->>CL: async with GitHubRESTClient() as client
    CL->>CL: __aenter__: httpx2.AsyncClient(base_url=GITHUB_API_BASE_URL)
    EP->>SV: GitHubPRReviewService(client).review_pull_request(owner, repository_name, n)
    SV->>AD: (constructor) GitHubAdapter(client)

    SV->>CL: get_repository(owner, repository_name)
    CL->>GH: GET /repos/{owner}/{repo}
    GH-->>CL: JSON
    CL->>CL: _parse_response (401, 403, 4xx/5xx mapped to GitHub*Error)<br/>_require_string(owner.login, name, default_branch)
    CL-->>SV: GitHubRepository(owner, name, default_branch)

    SV->>CL: get_pull_request(repository, n)
    CL->>GH: GET /repos/{owner}/{repo}/pulls/{n}
    CL-->>SV: GitHubPullRequest(number, title, body,<br/>base_ref, head_ref, base_sha, head_sha, repository)

    SV->>CL: list_pull_request_files(pull_request)
    loop page = 1, 2, ... until a page has fewer than PER_PAGE items
        CL->>GH: GET /repos/{owner}/{repo}/pulls/{n}/files?per_page&page
    end
    CL-->>SV: list[GitHubChangedFile(path, status, additions,<br/>deletions, changes, previous_path, patch)]

    SV->>AD: build_file_review_requests(pull_request, changed_files)
    AD->>AD: filter: status != "deleted" and suffix in ALLOWED_READ_EXTENSIONS
    loop each supported file (sequential)
        AD->>CL: get_file_content(repository, path, ref=head_sha)
        CL->>GH: GET /repos/{owner}/{repo}/contents/{path}?ref=head_sha
        CL->>CL: check type=="file", encoding=="base64"<br/>b64decode, utf-8, size within MAX_FILE_SIZE_BYTES
        CL-->>AD: GitHubFileContent(path, content, ref, sha)
    end
    AD->>AD: _build_pr_context gives PRContext(PR metadata + ALL changed_files)
    loop each supported file
        AD->>AD: _build_review_request gives ReviewRequest(task_type="review_refactor",<br/>instruction, code=content, review_context=PRContext)
    end
    AD-->>SV: list[GitHubFileReviewRequest(path, request)]

    loop each GitHubFileReviewRequest (sequential)
        SV->>WF: workflow_runner(file_request.request)
        note right of WF: full section-1 workflow per file,<br/>own UnitOfWork and WorkflowRun row
        WF-->>SV: ReviewResponse
        SV->>SV: append GitHubFileWorkflowResult(path, workflow_run_id,<br/>status, final_decision, summary)
        alt result.status == "failed"
            SV->>SV: workflow_failed = True (continue)
        else
            SV->>SV: append GitHubWorkflowFindings(path, workflow_run_id,<br/>findings=evaluation.findings)
        end
    end

    alt workflow_failed
        SV-->>EP: GitHubPullRequestReviewResponse(status="failed",<br/>github_review_id=None), nothing published
    else all files completed
        SV->>AD: publish_pull_request_review(pull_request, changed_files, workflow_findings)
        AD->>AD: build_review_draft: keep only status=="unresolved"
        loop each unresolved Finding
            AD->>AD: _build_review_comment:<br/>_parse_right_side_lines(patch) gives {line: hunk_no}<br/>location.line in a hunk, start_line in same hunk
            alt mappable
                AD->>AD: GitHubReviewComment(path, body, line, side="RIGHT", start_line)
            else not mappable
                AD->>AD: add to unmapped (listed in review body)
            end
        end
        alt zero unresolved findings
            AD-->>SV: None (no review posted)
        else
            AD->>AD: _build_review_body (counts + unmapped list)
            AD->>CL: create_pull_request_review(pull_request,<br/>commit_id=head_sha, body, comments)
            CL->>GH: POST /repos/{owner}/{repo}/pulls/{n}/reviews<br/>{commit_id, body, event:"COMMENT", comments[]}
            GH-->>CL: {id}
            CL-->>AD: review_id
            AD-->>SV: review_id
        end
        SV-->>EP: GitHubPullRequestReviewResponse(repository, n, head_sha,<br/>status="completed", workflows, github_review_id)
    end

    EP->>CL: __aexit__ calls close(), closing httpx2 client if owned
    alt GitHubIntegrationError raised anywhere
        EP-->>Caller: HTTP 502 Bad Gateway
    else result.status == "failed"
        EP-->>Caller: HTTP 500 + response body
    else
        EP-->>Caller: HTTP 202 GitHubPullRequestReviewResponse
    end
```

---

## 4. Evaluation benchmark

Run it with `python -m apps.evals.benchmark_runner [--cases-path benchmarks/cases] [--reports-path benchmarks/reports]`.

`benchmark_runner.py` does **not** call `rule_based.py`, `scoring.py` or
`decision_policy.py` itself. They run *inside* each workflow run:
`CodeWorkflow.run` calls `calculate_rule_score` and `calculate_execution_score`, and
`EvaluatorAgent.run` calls `calculate_llm_score`, `calculate_final_score` and
`determine_decision`. The benchmark reads their results from `response.evaluation`.
It then adds its own checks: finding matching, trusted behavior and security tests,
and analysis of the generated tests.

```mermaid
flowchart TB
    START(["_main(): argparse --cases-path / --reports-path"]) --> L1

    subgraph LOAD["Load and validate (benchmark_assets.py), before any LLM call"]
        L1["load_benchmark_case_files(cases_path)<br/>rglob('*.json'), BenchmarkCase.model_validate_json<br/>check case ids are unique"] --> L2[/"list[LoadedBenchmarkCase(case, path)]"/]
        L2 --> L3["discover_benchmark_test_assets(loaded)<br/>expectations.behavior gives test_behavior.py<br/>expectations.security gives test_security.py<br/>_read_test_asset: file beside the case JSON"]
        L3 --> L4[/"test_assets: {case_id: {filename: source}}"/]
    end

    L4 --> RB1

    subgraph RUN["run_benchmark(cases, test_assets)"]
        RB1["_required_test_sources for every case<br/>(raises BenchmarkAssetError early)"] --> RB2["WorkflowConfig from get_workflow_settings()"]
        RB2 --> RB3["test_generator = RecordingTestGeneratorAgent()<br/>workflow = CodeWorkflow(config, test_generator=test_generator)"]
        RB3 --> LOOP{"next BenchmarkCase?"}
        LOOP -- yes --> C1["test_generator.reset()"]
        C1 --> C2["ReviewRequest(task_type='review_refactor',<br/>instruction=case.instruction, code=case.source_code)<br/>save_artifacts defaults to True"]
        C2 --> WF

        subgraph WF["CodeWorkflow.run(request) (section 1)"]
            direction TB
            WF1["agents: reviewer, security_auditor, code_writer, test_generator"]
            WF1 --> WF2["tools/test_runner.run_pytest_for_code"]
            WF2 --> WF3["evals/rule_based.calculate_rule_score<br/>(uses tools/static_analyzer.find_dangerous_patterns)"]
            WF3 --> WF4["evals/scoring.calculate_execution_score"]
            WF4 --> WF5["EvaluatorAgent: scoring.calculate_llm_score,<br/>scoring.calculate_final_score"]
            WF5 --> WF6["evals/decision_policy.determine_decision<br/>retry / pass_with_warnings / pass"]
            WF6 -- "retry and rounds left" --> WF1
            WF6 -- "pass or max_rounds reached" --> WF7[/"ReviewResponse(final_code, evaluation, steps, ...)<br/>final_decision: pass / pass_with_warnings / unresolved / failed"/]
        end

        WF7 --> M1["match_finding_expectations(case, response)<br/>per BenchmarkFindingExpectation: same category,<br/>severity if set, all description_contains keywords,<br/>each actual finding used once"]
        M1 --> M2["benchmark_execution.evaluate_trusted_tests(final_code,<br/>test_behavior.py)<br/>calls run_pytest_for_code, then dimension_result_from_test_run"]
        M2 --> M3["evaluate_trusted_tests(final_code, test_security.py)"]
        M3 --> M4["benchmark_generated_tests.evaluate_generated_tests(final_code,<br/>test_generator.last_tests, case.expectations.tests)<br/>checks: execution, assertions,<br/>one _scenario_check per BenchmarkTestScenario,<br/>regression_detection = not_evaluated"]
        M4 --> M5[/"BenchmarkCaseResult(case_id, response, finding_matches,<br/>behavior_evaluation, security_evaluation, tests_evaluation)"/]
        M5 --> LOOP
    end

    LOOP -- no --> REP

    subgraph REPORT["build_benchmark_report(results, ...)"]
        REP["per case: BenchmarkCaseReport<br/>scores from response.evaluation,<br/>test_result = last 'test_runner' step metadata,<br/>finding_resolution_rate, duration = sum of step latencies,<br/>token totals from step.metadata['llm_usage']"] --> AGG["BenchmarkAggregateMetrics<br/>cases_passed / passed_with_warnings / retry / failed,<br/>average_*_score, finding_resolution_rate,<br/>finding_expectation_match_rate, retry_rate, tokens"]
        AGG --> META["BenchmarkModelConfig (get_llm_settings)<br/>BenchmarkPromptConfig (PROMPT_VERSIONS)"]
        META --> OUT[/"BenchmarkReport"/]
    end

    OUT --> W["write benchmarks/reports/benchmark_{timestamp}_{run_id}.json"]
    W --> CMP["(separate CLI) benchmark_compare.compare_benchmark_reports<br/>+ format_benchmark_comparison"]
```

**Benchmark schemas (`apps/schemas/benchmark.py`):** `BenchmarkCase(id, version,
category, instruction, source_code, expectations)` →
`BenchmarkExpectations(findings: list[BenchmarkFindingExpectation], behavior,
security, tests: list[BenchmarkTestScenario])` → `BenchmarkCaseResult` →
`BenchmarkCaseReport` → `BenchmarkReport(aggregate: BenchmarkAggregateMetrics)`.
A dimension result is `BenchmarkDimensionResult(status, passed, failed, total, details,
checks: list[BenchmarkCheckResult])`.
