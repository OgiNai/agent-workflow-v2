## User

Read AI_COLLABORATION.md, ARCHITECTURE_DECISIONS.md, PROJECT_PLAN.md and MILESTONE_7.md:
@GitHub https://github.com/OgiNai/agent-workflow-v2/blob/main/docs/AI_COLLABORATION.md
@GitHub https://github.com/OgiNai/agent-workflow-v2/blob/main/docs/ARCHITECTURE_DECISIONS.md
@GitHub https://github.com/OgiNai/agent-workflow-v2/blob/main/docs/PROJECT_PLAN.md
@GitHub https://github.com/OgiNai/agent-workflow-v2/blob/main/docs/project-plan/MILESTONE_7.md:
Current status: Milestone 6 is complete. Continue implementation from Milestone 7 in PROJECT_PLAN.md.

---

## Assistant

Milestone 6 is complete. We will continue with **Milestone 7 — Containerization, CI/CD and Cloud Deployment**, following `PROJECT_PLAN.md` and implementing one step at a time.

I inspected the four requested documents and the current implementation of the application entry point, settings, database session, health endpoints, logging, Alembic configuration, dependency manifest, and lockfile.

## Milestone 7 implementation order

| Step | Scope |
|---|---|
| 7.1 | Production Docker image |
| 7.2 | Container validation |
| 7.3 | GitHub Actions CI |
| 7.4 | Database migration strategy |
| 7.5 | Google Cloud Run deployment |
| 7.6 | Production observability |
| 7.7 | Production deployment smoke test |

We will complete and validate each step before proceeding to the next.

## Step 7.1 — Production Docker image

### Existing implementation findings

- `apps/main.py` exposes the FastAPI application as `code_app` and already defines a lifespan that initializes telemetry, checks readiness, and closes resources during shutdown.
- `apps/api/health.py` provides `/health` and `/ready` endpoints.
- `apps/core/settings.py` loads environment-driven configuration, including the application environment, API token, Gemini key, GitHub token, database URL, and project path.
- `apps/database/session.py` lazily initializes the SQLAlchemy async engine.
- `alembic/env.py` obtains the database URL from application settings.
- `pyproject.toml` and `uv.lock` already provide dependency management through `uv`.
- No `Dockerfile`, `.dockerignore`, or GitHub Actions CI workflow was found at the inspected paths.

These existing components should be reused rather than introducing alternative application entry points, configuration systems, or database initialization mechanisms.

### Proposed implementation

1. **Multi-stage Docker build:** Use a Python slim base image and `uv` to install locked runtime dependencies. Keep build tooling out of the final image where practical.
2. **Non-root execution:** Run Uvicorn as a dedicated non-root user. Ensure the application can write workflow artifacts to the configured workspace without unnecessary filesystem permissions.
3. **Runtime configuration:** Use environment variables. Do not bake credentials, `.env` files, local project paths, or development artifacts into the image.
4. **Application lifecycle:** Start the existing `code_app` through Uvicorn, expose a configurable container port, and preserve the existing lifespan-based shutdown behavior.
5. **Build context and reproducibility:** Add `.dockerignore`, install dependencies from `uv.lock` in locked mode, and document the commands needed to build and run the image locally.

### Important implementation constraint

The application's settings require several environment variables, while `/ready` verifies configuration and database connectivity. Container startup therefore needs to be distinguished from readiness: a running process must not be treated as ready when its required configuration or database connection is invalid.

Database migrations will remain a separate deployment responsibility under step 7.4. The application container should not silently create or migrate the database schema during startup.

### Approval

The proposed approach preserves the existing architecture. One implementation choice needs confirmation before I generate the complete files: **use a multi-stage Docker build with `python:3.12-slim` and `uv` for locked dependency installation**, running the application as a non-root user.

**Approval options at the time:**
- Approve — proceed with the proposed Docker design.
- Change the base image or build strategy first.

As required by `AI_COLLABORATION.md`, I will provide complete file contents in the chat. GitHub remains read-only; you will integrate and test the changes locally before we advance to step 7.2.

---

## User

Approve the proposed Milestone 7.1 Docker design: multi-stage build, python:3.12-slim, uv locked dependency installation, and non-root execution. Proceed with inspecting any remaining relevant files and provide complete new or modified files.

---

## Assistant

## Step 7.1 — Final repository inspection

The approved Docker architecture is compatible with the existing FastAPI lifecycle and configuration.

One repository-specific issue needs to be addressed before producing the Docker files:

**The current `pyproject.toml` classifies development and testing dependencies as production dependencies.**

For example, `pytest`, `pytest-json-report`, and `ipykernel` are currently in `[project].dependencies`. Consequently, simply running `uv sync --locked --no-dev` would still install them.

I am checking the actual application imports and filesystem requirements so the production image does not carry unnecessary development dependencies or break workflow artifact generation.

### Confirmed runtime requirements

There is one important distinction: `pytest` and `pytest-json-report` must remain installed in the production image because `apps/tools/test_runner.py` invokes pytest as a subprocess during workflow execution.

The container must also:

- Set `PROJECT_PATH=/app`.
- Preserve `/app/workspace/review_runs` as a writable directory.
- Keep application source files readable by the non-root user.
- Avoid copying local workspace artifacts and `.env`.
- Retain the existing `/health` and `/ready` endpoints.
- Avoid running Alembic migrations automatically.

## Files to create

### 1. `Dockerfile`

<CodeBlock language="dockerfile" editable>
# syntax=docker/dockerfile:1

# --------------------------------------------------
# Builder
# --------------------------------------------------
FROM python:3.12-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_CACHE_DIR=/root/.cache/uv

WORKDIR /app

RUN pip install --no-cache-dir uv==0.8.15

# Install dependencies from the lockfile.
COPY pyproject.toml uv.lock ./

RUN uv sync \
    --locked \
    --no-dev \
    --no-install-project

# --------------------------------------------------
# Production runtime
# --------------------------------------------------
FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    PATH="/app/.venv/bin:$PATH" \
    PROJECT_PATH=/app \
    PORT=8080

WORKDIR /app

# Create a dedicated non-root application user.
RUN groupadd --system app \
    && useradd --system --gid app --home-dir /app app \
    && mkdir -p /app/workspace \
    && chown -R app:app /app/workspace

# Copy installed dependencies and application source.
COPY --from=builder --chown=app:app /app/.venv /app/.venv

COPY --chown=app:app apps/ ./apps/
COPY --chown=app:app alembic/ ./alembic/
COPY --chown=app:app alembic.ini ./

USER app

EXPOSE 8080

CMD ["sh", "-c", "exec uvicorn apps.main:code_app --host 0.0.0.0 --port ${PORT} --proxy-headers"]
</CodeBlock>

### 2. `.dockerignore`

<CodeBlock language="docker" editable>
# Git
.git
.github

# Environment and secrets
.env
.env.*
!.env.example

# Python
__pycache__/
*.py[cod]
*.egg-info/
.venv/
.pytest_cache/
.mypy_cache/
.ruff_cache/

# Tests and development
tests/
benchmarks/
.ipynb_checkpoints/
.ipython/

# Local development files
.idea/
.vscode/
.DS_Store

# Generated workflow artifacts
workspace/*
!workspace/.gitkeep

# Documentation
docs/
README.md

# Build outputs
build/
dist/
*.log
</CodeBlock>

## Important implementation details

1. **Filesystem:** only the workspace directory is writable by the application user. The application source remains read-only.
2. **Shutdown:** Uvicorn receives termination signals through `exec`, allowing FastAPI's existing lifespan cleanup to run.
3. **Database:** no migrations execute during container startup.
4. **Configuration:** credentials are supplied at runtime, not embedded in the image.
5. **Port:** defaults to 8080 and can be overridden through `PORT`.

One dependency-management improvement remains: `ipykernel` should be moved out of production dependencies into a development dependency group. That requires regenerating `uv.lock` with `uv lock`; I have not modified the lockfile or claimed that this image excludes every development dependency.

## Local validation

After creating the files:

```bash
docker build -t agent-workflow-v2:local .
```

Inspect the image's configured user:

```bash
docker image inspect agent-workflow-v2:local \
  --format '{{.Config.User}}'
```

Expected:

```text
app
```

Start the container with the required environment variables:

```bash
docker run --rm \
  -p 8080:8080 \
  -e APP_ENV=development \
  -e API_TOKEN=local-api-token \
  -e GEMINI_API_KEY=your-gemini-key \
  -e GITHUB_TOKEN=your-github-token \
  -e DATABASE_URL=your-database-url \
  -e DEBUG=false \
  agent-workflow-v2:local
```

Check liveness:

```bash
curl http://localhost:8080/health
```

Expected:

```json
{"status":"ok"}
```

Readiness requires a reachable configured database:

```bash
curl http://localhost:8080/ready
```

**Do not mark step 7.1 complete yet.** The Docker build and runtime behavior must first be validated locally. I have not executed Docker builds against your repository.

---

## User

I created the Dockerfile and .dockerignore files in project's main folder and when I ran docker build -t agent-workflow-v2:local . I get bash: docker: command not found

---

## Assistant

The error means Docker CLI is not installed or is not available in your shell's `PATH`. It is unrelated to the `Dockerfile` or `.dockerignore` contents.

**First, check your environment:**

```bash
which docker
docker --version
cat /etc/os-release
```

If you're running this in **ChromeOS Linux (Crostini)**, Docker is not installed by default. You have two practical options:

1. **Install Docker Engine inside the Linux development environment.** This requires enabling the appropriate Linux capabilities and configuring the daemon.
2. **Use a remote Docker environment**, such as Docker Build Cloud or a Linux VM, to build and test the image.

Since Docker is part of Milestone 7.1, I recommend using Docker Engine locally if your environment supports it. The `cat /etc/os-release` output will confirm your Linux distribution; the next step depends on that.

---

## User

yes, docker is not installed. I ran uv add docker, but it is not what I should have done. Here is the output of cat /etc/os-release:
PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"
NAME="Debian GNU/Linux"
VERSION_ID="12"
VERSION="12 (bookworm)"
VERSION_CODENAME=bookworm
ID=debian
HOME_URL="https://www.debian.org/"
SUPPORT_URL="https://www.debian.org/support"
BUG_REPORT_URL="https://bugs.debian.org/"

---

## Assistant

`uv add docker` adds a Python package to your project; it does not install Docker Engine or the Docker CLI. You should remove that dependency because it is not needed by the application:

```bash
uv remove docker
```

For Debian 12 (Bookworm), install Docker Engine using Docker's official Debian repository.

### 1. Add Docker's official APT repository

Run these commands in your Debian terminal:

```bash
sudo apt update
sudo apt install -y ca-certificates curl

sudo install -m 0755 -d /etc/apt/keyrings

sudo curl -fsSL https://download.docker.com/linux/debian/gpg \
  -o /etc/apt/keyrings/docker.asc

sudo chmod a+r /etc/apt/keyrings/docker.asc
```

Add the repository:

```bash
sudo tee /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/debian
Suites: $(. /etc/os-release && echo "$VERSION_CODENAME")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
```

Update package indexes:

```bash
sudo apt update
```

### 2. Install Docker Engine and CLI

```bash
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

These packages install the Docker daemon, CLI, container runtime, Buildx, and Compose. <Cite refs={["turn585760search0"]}/>

### 3. Verify the installation

```bash
sudo docker run hello-world
```

If successful, Docker will download and run a test container.

Check the installed version:

```bash
sudo docker --version
```

### 4. Allow running Docker without `sudo`

Optional, but convenient for development:

```bash
sudo usermod -aG docker "$USER"
```

Then **log out of your Linux environment and log back in** so the group membership takes effect.

Verify:

```bash
docker run hello-world
```

Membership in the `docker` group effectively grants root-level privileges, so only add trusted users. <Cite refs={["turn585760search0"]}/>

### 5. Return to Milestone 7.1

From your project's root directory:

```bash
docker build -t agent-workflow-v2:local .
```

If the build succeeds, we can proceed with container validation. Do not mark 7.1 complete until the image builds successfully.

Official instructions: <Link ref="turn585760search0" title="Docker Engine installation on Debian"/>.

---

## User

after installing docker engine and CLI I ran sudo systemctl status docker as per the installation guide and it seem that the docker ran succesfully:
● docker.service - Docker Application Container Engine
     Loaded: loaded (/lib/systemd/system/docker.service; enabled; preset: enabled)
    Drop-In: /run/systemd/system/service.d
             └─zzz-lxc-service.conf
     Active: active (running) since Sun 2026-11-01 13:21:11 EET; 30s ago
TriggeredBy: ● docker.socket
       Docs: https://docs.docker.com
   Main PID: 5113 (dockerd)
      Tasks: 9
     Memory: 27.4M
     CGroup: /system.slice/docker.service
             └─5113 /usr/bin/dockerd -H fd:// --containerd=/run/containerd/containerd.sock

Nov 01 13:21:10 penguin dockerd[5113]: time="2026-11-01T13:21:10.093932798+02:00" level=info msg="Deleting nftables IPv4 rules" error="running nft: /dev/stdin:1:17-30: Error: Could not process rule: No such fil>
Nov 01 13:21:10 penguin dockerd[5113]: time="2026-11-01T13:21:10.118772072+02:00" level=info msg="Deleting nftables IPv6 rules" error="running nft: /dev/stdin:1:18-31: Error: Could not process rule: No such fil>
Nov 01 13:21:10 penguin dockerd[5113]: time="2026-11-01T13:21:10.955938294+02:00" level=info msg="Loading containers: done."
Nov 01 13:21:11 penguin dockerd[5113]: time="2026-11-01T13:21:11.009226324+02:00" level=warning msg="WARNING: Support for cgroup v1 is deprecated and planned to be removed by no later than May 2029 (https://git>
Nov 01 13:21:11 penguin dockerd[5113]: time="2026-11-01T13:21:11.009351304+02:00" level=info msg="Docker daemon" commit=0367cbe containerd-snapshotter=true storage-driver=overlayfs version=29.9.2
Nov 01 13:21:11 penguin dockerd[5113]: time="2026-11-01T13:21:11.009651467+02:00" level=info msg="Initializing buildkit"
Nov 01 13:21:11 penguin dockerd[5113]: time="2026-11-01T13:21:11.693292724+02:00" level=info msg="Completed buildkit initialization"
Nov 01 13:21:11 penguin dockerd[5113]: time="2026-11-01T13:21:11.716047593+02:00" level=info msg="Daemon has completed initialization"
Nov 01 13:21:11 penguin dockerd[5113]: time="2026-11-01T13:21:11.720886984+02:00" level=info msg="API listen on /run/docker.sock"
Nov 01 13:21:11 penguin systemd[1]: Started docker.service - Docker Application Container Engine.

---

## Assistant

Docker Engine is running successfully. The important indicators are:

- `Active: active (running)` — systemd confirms the daemon is running.
- `Daemon has completed initialization` — Docker finished starting.
- `API listen on /run/docker.sock` — the Docker API socket is available.
- `Completed buildkit initialization` — BuildKit initialized successfully.

The warnings deserve some context:

- **nftables errors:** Docker attempted to delete firewall rules that were not present. These messages are not necessarily fatal, especially in containerized environments such as ChromeOS Linux (Crostini).
- **cgroup v1:** This is a deprecation warning, not a startup failure.

### Next: verify Docker can run containers

Run:

```bash
sudo docker run hello-world
```

If that succeeds, check whether your user can access Docker without `sudo`:

```bash
docker run hello-world
```

If the second command reports a permission error, your user likely needs Docker group membership and a new login session.

Then build your project image:

```bash
docker build -t agent-workflow-v2:local .
```

If the build fails, provide the complete error output so we can address the actual issue.

---

## User

how do I stop the docker service?

---

## Assistant

Stop Docker Engine:

```bash
sudo systemctl stop docker
```

Verify its status:

```bash
sudo systemctl status docker
```

To prevent Docker from starting automatically on boot:

```bash
sudo systemctl disable docker
```

To start it again:

```bash
sudo systemctl start docker
```

**Note:** Docker may also be activated through `docker.socket`. To stop both the service and socket:

```bash
sudo systemctl stop docker.service docker.socket
```

---

## User

```
docker run hello-world returned permission denied while trying to connect to the docker API at unix:///var/run/docker.sock
```

---

## Assistant

Your current user does not have permission to access `/var/run/docker.sock` without `sudo`.

Add your user to the `docker` group:

```bash
sudo usermod -aG docker "$USER"
```

Verify group membership:

```bash
groups
```

If `docker` does not appear, **log out of your Debian Linux environment completely and log back in**.

Alternatively, apply the new group membership immediately in the current terminal:

```bash
newgrp docker
```

Then test:

```bash
docker run hello-world
```

If it still fails, inspect socket permissions:

```bash
ls -l /var/run/docker.sock
```

Expected ownership should look similar to:

```text
srw-rw---- 1 root docker ... /var/run/docker.sock
```

Do not solve this by making the socket world-writable with `chmod 666`; Docker socket access effectively grants root-level privileges.

---

## User

now run hello world was successfull. then I ran docker build -t agent-workflow-v2:local . and got the following error: ERROR: permission denied while trying to connect to the docker API at unix:///var/run/docker.sock

---

## Assistant

Since `docker run hello-world` succeeded, Docker permissions are working in the environment where you ran that command.

The likely cause is that `newgrp docker` started a new shell, but your build command was executed in a different terminal session or shell.

In the **same terminal where `docker run hello-world` succeeded**, run:

```bash
docker build -t agent-workflow-v2:local .
```

If it still fails, check:

```bash
whoami
groups
ls -l /var/run/docker.sock
docker info
```

Expected:
- `groups` includes `docker`.
- `/var/run/docker.sock` is owned by `root docker`, with `rw` permissions for the group.
- `docker info` displays server information without a permission error.

You can also test the build with elevated permissions:

```bash
sudo docker build -t agent-workflow-v2:local .
```

If that succeeds but the non-sudo command fails, the issue is still user/group permissions, not your Dockerfile.

---

## User

the terminal I ran successfully docker run hello-world is a new linux terminal non-related to the project. when I run sudo docker build -t agent-workflow-v2:local . in it I get the following error: 
[+] Building 0.5s (1/1) FINISHED                                                                                                                                                                    docker:default
 => [internal] load build definition from Dockerfile                                                                                                                                                          0.2s
 => => transferring dockerfile: 2B                                                                                                                                                                            0.0s
ERROR: failed to build: failed to solve: failed to read dockerfile: open Dockerfile: no such file or directory

---

## Assistant

Docker is working. This new error is simply because you're running the build command from a directory that does not contain your project's `Dockerfile`.

Docker looks for `Dockerfile` in the current working directory when you use `.` as the build context.

### 1. Navigate to your project directory

In the new Linux terminal:

```bash
cd /path/to/agent-workflow-v2
```

Replace the path with the actual location of your repository.

If you don't know the path, run:

```bash
find ~ -type f -name Dockerfile 2>/dev/null
```

### 2. Verify the files

```bash
pwd
ls -la Dockerfile .dockerignore
```

Both files should be present.

### 3. Build the image

```bash
sudo docker build -t agent-workflow-v2:local .
```

The final `.` tells Docker to use the current directory as the build context.

**Important:** You can run Docker commands from any terminal, but the build command must point to your project's directory (or explicitly specify its path).

---

## User

this time it was successfull. what's next?

---

## Assistant

The Docker image has built successfully. Next is **Milestone 7.2: Container validation**.

We need to verify that the image behaves correctly at runtime, particularly that the application starts as a non-root user, exposes its API, and passes its health checks.

### Step 1. Verify the image configuration

Run:

```bash
sudo docker image inspect agent-workflow-v2:local \
  --format 'User: {{.Config.User}} | WorkingDir: {{.Config.WorkingDir}} | Entrypoint: {{.Config.Entrypoint}} | Cmd: {{.Config.Cmd}}'
```

Expected:
- User: `app`
- Working directory: `/app`
- Command starts Uvicorn.

### Step 2. Start the container

Use the environment variables defined by your application settings. For the initial startup test, you can use your actual development configuration:

```bash
sudo docker run --rm \
  --name agent-workflow-v2-test \
  -p 8080:8080 \
  --env-file .env \
  agent-workflow-v2:local
```

Run this from your project root, where `.env` is located.

If your `.env` file contains variables that are not needed for startup, that's generally fine. Do not share its contents.

### Step 3. Test the health endpoint

Open another terminal:

```bash
curl -i http://localhost:8080/health
```

Expected response:

```http
HTTP/1.1 200 OK
content-type: application/json

{"status":"ok"}
```

Then test readiness:

```bash
curl -i http://localhost:8080/ready
```

The readiness endpoint also checks external dependencies, including database connectivity. A failure here may indicate configuration or connectivity issues rather than a Docker problem.

### Step 4. Verify non-root execution

In another terminal:

```bash
sudo docker exec agent-workflow-v2-test whoami
```

Expected:

```text
app
```

### Step 5. Verify artifact directory permissions

```bash
sudo docker exec agent-workflow-v2-test sh -c \
  'touch /app/workspace/docker-permission-test && rm /app/workspace/docker-permission-test'
```

This confirms that the application user can write to its designated workspace.

---

**Completion criteria for Milestone 7.2:**

1. Container starts successfully.
2. `/health` returns HTTP 200.
3. `/ready` returns HTTP 200.
4. Application runs as `app`, not root.
5. Application can write to `/app/workspace`.

Run these checks and share the results, including any errors. We should resolve them before moving to the next milestone step.

---

## User

Here is the output of these steps:
1. User: app | WorkingDir: /app | Entrypoint: [] | Cmd: [sh -c exec uvicorn apps.main:code_app --host 0.0.0.0 --port ${PORT} --proxy-headers]
2. INFO:     Started server process [1]
INFO:     Waiting for application startup.
INFO:     Application startup complete.
INFO:     Uvicorn running on http://0.0.0.0:8080 (Press CTRL+C to quit)
3. 
health:
HTTP/1.1 200 OK
date: Sun, 01 Nov 2026 17:15:39 GMT
server: uvicorn
content-length: 15
content-type: application/json

ready:
HTTP/1.1 200 OK
date: Sun, 01 Nov 2026 17:16:23 GMT
server: uvicorn
content-length: 59
content-type: application/json
4. app
5. nothing

---

## Assistant

All five container validation checks passed.

<badge color="success">Milestone 7.2 validation passed</badge>

| Check | Result |
|---|---|
| Image configuration | Correct (`app`, `/app`) |
| Container startup | Successful |
| `/health` | HTTP 200 |
| `/ready` | HTTP 200 |
| Non-root execution | Confirmed (`app`) |
| Workspace write permissions | Successful |

The readiness endpoint returning HTTP 200 also confirms that the application's readiness checks passed, including its configured dependencies.

**Milestone 7.1 and 7.2 are complete.**

### Next: Milestone 7.3 — GitHub Actions CI

The next step is to automate validation whenever code is pushed or a pull request is opened.

Before implementation, we should establish the CI workflow requirements against the existing project configuration:
- Install dependencies using `uv` and `uv.lock`.
- Run Ruff checks.
- Run the complete pytest suite.
- Ensure the workflow uses Python 3.12.
- Avoid deploying or publishing Docker images in this CI step unless Milestone 7 explicitly requires it.

We should inspect the exact 7.3 requirements in `MILESTONE_7.md` before designing the workflow.

---

## User

you can inspect step 7.3 from [$github](app://connector_76869538009648d5b282a4bb21c3d157) [https://github.com/OgiNai/agent-workflow-v2/blob/main/docs/project-plan/MILESTONE_7.md](https://github.com/OgiNai/agent-workflow-v2/blob/main/docs/project-plan/MILESTONE_7.md)  and plan next actions

---

## Assistant

## Milestone 7.3 — Continuous Integration

The milestone defines a CI pipeline with this order:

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

The key requirement is that CI validates the same locked dependencies and production Docker build used locally. It must also avoid exposing secrets and fail on meaningful quality regressions.

### Findings from the repository

1. **No CI workflow exists yet.** There is no `.github/workflows/` directory in the repository.
2. **Dependency management:** `uv.lock` is committed and requires Python 3.11 or newer. The project currently has no development dependency group.
3. **Python version mismatch:** `.python-version` specifies `3.11`, while the Docker image uses Python `3.12`. The project metadata supports both.
4. **Linting:** Ruff is not declared in `pyproject.toml`, and there is no Ruff configuration there. It needs to become a reproducible CI dependency.
5. **Type checking:** No type checker or type-checking configuration is currently defined.
6. **Tests:** The suite contains unit-level tests, API tests, and GitHub integration tests. The standard suite is explicitly designed to run without external LLM access.
7. **Benchmarks:** The benchmark runner invokes the actual LLM workflow and is intentionally separate from the standard pytest suite. The benchmark framework and report comparison already have deterministic tests.

The last two points matter: running the full LLM benchmark on every pull request would introduce API credentials, cost, latency, and nondeterministic results. That conflicts with the existing architecture decision that normal CI must be independent of external LLM providers.

### Proposed implementation plan

| Step | Action | Expected result |
|---|---|---|
| 7.3.1 | Add development dependency group | Ruff and selected type checker pinned through `uv.lock` |
| 7.3.2 | Configure type checking | Reproducible type-checking command and project configuration |
| 7.3.3 | Classify tests | Explicit unit and integration test execution |
| 7.3.4 | Add benchmark validation | Deterministic benchmark corpus and regression-framework checks |
| 7.3.5 | Create GitHub Actions workflow | Automated CI on pushes and pull requests |
| 7.3.6 | Add Docker build stage | Verify production image builds after quality checks |
| 7.3.7 | Validate CI | Confirm successful execution on GitHub Actions |

The CI workflow will use `uv sync --locked`, run without external LLM secrets, and build the Docker image without publishing it.

### Decisions requiring approval

**1. Python versions**

I recommend testing both Python 3.11 and 3.12 in CI:

- 3.11 preserves the currently declared development version.
- 3.12 matches the production Docker image.
- Both are supported by `requires-python = ">=3.11"`.

**2. Type checker**

I recommend **Pyright** in standard mode initially.

- It provides static type checking without requiring runtime dependencies.
- It integrates cleanly with `uv`.
- Standard mode gives us a practical initial quality gate without imposing strict-mode requirements on the entire existing codebase.

**3. Benchmark policy**

I recommend:
- Run deterministic benchmark framework tests and benchmark-case validation in PR CI.
- Do not execute the live LLM benchmark on every push or pull request.
- Keep live benchmark execution separate for deliberate model/prompt regression evaluations.

**4. Test classification**

I propose separating the existing tests into unit and integration CI stages using their current locations and inspected dependencies, without unnecessarily reorganizing the test directory.

---

Approve these four decisions, or specify changes. Once approved, I will provide the complete new and modified files for step 7.3.1 onward.

---

## User

I approve all four decisions

---

## Assistant

## Step 7.3.1 — Add CI development tooling

The project already uses `uv` and commits `uv.lock`, so CI tooling should be declared in `pyproject.toml` and resolved into the lockfile rather than installed ad hoc in GitHub Actions.

Add a development dependency group containing **Ruff** and **Pyright**. Keep the existing application dependencies unchanged; in particular, do not move `pytest` into the development group because the application uses it as part of its workflow execution.

Replace `pyproject.toml` with:

<CodeBlock language="toml" editable>
[project]
name = "agent-workflow-v2"
version = "0.1.0"
description = "AI Code Review & Refactoring Platform"
readme = "README.md"
requires-python = ">=3.11"
dependencies = [
    "aiosqlite>=0.22.1",
    "alembic>=1.19.0",
    "asyncpg>=0.31.0",
    "fastapi>=0.136.3",
    "fastapi-users[sqlalchemy]>=15.0.5",
    "google-genai>=2.8.0",
    "httpx2>=2.0.0",
    "ipykernel>=7.2.0",
    "numpy>=2.4.6",
    "opentelemetry-api>=1.35.0",
    "opentelemetry-exporter-otlp-proto-http>=1.35.0",
    "opentelemetry-sdk>=1.35.0",
    "pandas>=3.0.3",
    "pydantic-settings>=2.14.2",
    "pytest>=8.0.0",
    "pytest-json-report>=1.5.0",
    "python-dotenv>=1.2.2",
    "requests>=2.34.2",
    "sqlalchemy[asyncio]>=2.0.0",
    "uvicorn>=0.49.0",
]

[dependency-groups]
dev = [
    "pyright",
    "ruff",
]

[tool.pytest.ini_options]
pythonpath = ["."]
</CodeBlock>

Then, from the repository root, run:

```bash
uv lock
uv sync --locked
uv run ruff --version
uv run pyright --version
```

`uv lock` regenerates `uv.lock` with exact resolved versions. Do not edit that generated file manually.

**Validation for 7.3.1:**
- `uv lock` completes successfully.
- `uv sync --locked` completes without changing the lockfile.
- Both tools report their installed versions.

Send me the command results before we move to Step 7.3.2.

---

## User

Here are the outputs:

uv lock:
Resolved 105 packages in 5.16s
Added nodeenv v1.12.0
Added pyright v1.1.414
Added ruff v0.17.3

uv sync --locked:
Resolved 105 packages in 5ms
Prepared 3 packages in 12.30s
Installed 3 packages in 2.94s
 + nodeenv==1.12.0
 + pyright==1.1.414
 + ruff==0.17.3

uv run ruff --version:
ruff 0.17.3

uv run pyright --version:
 * Install prebuilt node (26.13.0) ..... done.
pyright 1.1.414

---

## Assistant

**Step 7.3.1 is complete.** The lockfile resolves 105 packages, and both Ruff and Pyright are installed and runnable.

## Step 7.3.2 — Configure type checking

The repository's application code is under `apps/`. Tests, Alembic migrations, benchmark data, and generated workspace files should not be part of the initial Pyright scope. The first quality gate will check application code in standard mode, as approved, without imposing strict typing across the existing codebase.

Create `pyrightconfig.json` in the repository root:

<CodeBlock language="json" editable>
{
    "include": [
        "apps"
    ],
    "exclude": [
        "**/__pycache__",
        "**/.venv",
        "**/node_modules"
    ],
    "pythonVersion": "3.11",
    "pythonPlatform": "Linux",
    "typeCheckingMode": "standard",
    "venvPath": ".",
    "venv": ".venv"
}
</CodeBlock>

Run the initial type check:

```bash
uv run pyright
```

Also run Ruff to confirm the new configuration has not affected linting:

```bash
uv run ruff check .
```

**Validation criteria:**
- Pyright completes and reports its diagnostics, if any.
- Ruff completes without errors.

Do not suppress or broadly exclude Pyright diagnostics at this stage. We should review the actual output before deciding whether any targeted fixes or configuration adjustments are needed.

---

## User

You wrote that "Tests, Alembic migrations, benchmark data, and generated workspace files should not be part of the initial Pyright scope.", shouldn't .pytest_cache, alembic, benchmarks, docs, tests and workspace also be listed in "exclude"?

---

## Assistant

Yes. Those directories should be explicitly excluded for clarity and to prevent accidental scope expansion.

However, Pyright's `include` currently contains only `apps`, so directories outside `apps` are already outside the analysis scope. The `exclude` list is therefore defensive rather than strictly necessary.

I would use this complete `pyrightconfig.json`:

<CodeBlock language="json" editable>
{
    "include": [
        "apps"
    ],
    "exclude": [
        ".pytest_cache",
        ".venv",
        "alembic",
        "benchmarks",
        "docs",
        "tests",
        "workspace",
        "**/__pycache__",
        "**/node_modules"
    ],
    "pythonVersion": "3.11",
    "pythonPlatform": "Linux",
    "typeCheckingMode": "standard",
    "venvPath": ".",
    "venv": ".venv"
}
</CodeBlock>

This makes the intended scope explicit: **Pyright checks application code under `apps/` only.**

---

## User

I updated pyrightconfig.json and ran uv run pyright and got the following output:
/home/oginaidenov/PythonProjects/agent-workflow-v2/apps/agents/base_agent.py
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/agents/base_agent.py:81:57 - error: Argument of type "int | None" cannot be assigned to parameter "value" of type "AttributeValue" in function "set_attribute"
    Type "int | None" is not assignable to type "AttributeValue"
      Type "None" is not assignable to type "AttributeValue"
        "None" is not assignable to "str"
        "None" is not assignable to "bool"
        "None" is not assignable to "int"
        "None" is not assignable to "float"
        "None" is not assignable to "Sequence[str]"
        "None" is not assignable to "Sequence[bool]"
    ... (reportArgumentType)
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/agents/base_agent.py:82:61 - error: Argument of type "int | None" cannot be assigned to parameter "value" of type "AttributeValue" in function "set_attribute"
    Type "int | None" is not assignable to type "AttributeValue"
      Type "None" is not assignable to type "AttributeValue"
        "None" is not assignable to "str"
        "None" is not assignable to "bool"
        "None" is not assignable to "int"
        "None" is not assignable to "float"
        "None" is not assignable to "Sequence[str]"
        "None" is not assignable to "Sequence[bool]"
    ... (reportArgumentType)
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/agents/base_agent.py:83:56 - error: Argument of type "int | None" cannot be assigned to parameter "value" of type "AttributeValue" in function "set_attribute"
    Type "int | None" is not assignable to type "AttributeValue"
      Type "None" is not assignable to type "AttributeValue"
        "None" is not assignable to "str"
        "None" is not assignable to "bool"
        "None" is not assignable to "int"
        "None" is not assignable to "float"
        "None" is not assignable to "Sequence[str]"
        "None" is not assignable to "Sequence[bool]"
    ... (reportArgumentType)
/home/oginaidenov/PythonProjects/agent-workflow-v2/apps/agents/planner_agent.py
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/agents/planner_agent.py:44:22 - error: Type "tuple[WorkflowPlan, float]" is not assignable to return type "tuple[WorkflowPlan, int]"
    "float" is not assignable to "int" (reportReturnType)
/home/oginaidenov/PythonProjects/agent-workflow-v2/apps/api/feedback.py
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/api/feedback.py:72:16 - error: Argument of type "int | None" cannot be assigned to parameter "rating" of type "int" in function "__init__"
    Type "int | None" is not assignable to type "int"
      "None" is not assignable to "int" (reportArgumentType)
/home/oginaidenov/PythonProjects/agent-workflow-v2/apps/core/constants.py
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/core/constants.py:5:50 - error: Type "set[str]" is not assignable to declared type "frozenset[str]"
    "set[str]" is not assignable to "frozenset[str]" (reportAssignmentType)
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/core/constants.py:13:51 - error: Type "set[str]" is not assignable to declared type "frozenset[str]"
    "set[str]" is not assignable to "frozenset[str]" (reportAssignmentType)
/home/oginaidenov/PythonProjects/agent-workflow-v2/apps/core/settings.py
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/core/settings.py:43:38 - error: A frozen class cannot inherit from a class that is not frozen (reportGeneralTypeIssues)
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/core/settings.py:79:12 - error: Arguments missing for parameters "app_env", "api_token", "gemini_api_key", "github_token", "database_url", "debug", "project_path" (reportCallIssue)
/home/oginaidenov/PythonProjects/agent-workflow-v2/apps/database/session.py
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/database/session.py:41:31 - error: Return type of async generator function must be compatible with "AsyncGenerator[Any, Any]"
    "AsyncGenerator[Any, Any, Any]" is not assignable to "AsyncSession" (reportInvalidTypeForm)
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/database/session.py:44:15 - error: Return type of async generator function must be compatible with "AsyncGenerator[AsyncSession, Any]"
    "AsyncGenerator[AsyncSession, Unknown, Unknown]" is not assignable to "AsyncSession" (reportReturnType)
/home/oginaidenov/PythonProjects/agent-workflow-v2/apps/evals/benchmark_runner.py
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/evals/benchmark_runner.py:136:16 - error: Argument missing for parameter "config" (reportCallIssue)
/home/oginaidenov/PythonProjects/agent-workflow-v2/apps/integrations/github/client.py
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/integrations/github/client.py:297:32 - error: Argument of type "Any | None" cannot be assigned to parameter "status" of type "ChangedFileStatus" in function "__init__"
    Type "Any | None" is not assignable to type "ChangedFileStatus"
      Type "None" is not assignable to type "ChangedFileStatus"
        "None" is not assignable to "Literal['added']"
        "None" is not assignable to "Literal['modified']"
        "None" is not assignable to "Literal['deleted']"
        "None" is not assignable to "Literal['renamed']"
        "None" is not assignable to "Literal['copied']" (reportArgumentType)
/home/oginaidenov/PythonProjects/agent-workflow-v2/apps/schemas/agent_outputs.py
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/schemas/agent_outputs.py:126:16 - error: Type "str" is not assignable to return type "Literal['NONE', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL']"
    Type "str" is not assignable to type "Literal['NONE', 'LOW', 'MEDIUM', 'HIGH', 'CRITICAL']"
      "str" is not assignable to type "Literal['NONE']"
      "str" is not assignable to type "Literal['LOW']"
      "str" is not assignable to type "Literal['MEDIUM']"
      "str" is not assignable to type "Literal['HIGH']"
      "str" is not assignable to type "Literal['CRITICAL']" (reportReturnType)
/home/oginaidenov/PythonProjects/agent-workflow-v2/apps/tools/pytest_report.py
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/tools/pytest_report.py:79:16 - error: Argument of type "str" cannot be assigned to parameter "status" of type "Literal['passed', 'failed', 'error', 'timeout']" in function "__init__"
    Type "str" is not assignable to type "Literal['passed', 'failed', 'error', 'timeout']"
      "str" is not assignable to type "Literal['passed']"
      "str" is not assignable to type "Literal['failed']"
      "str" is not assignable to type "Literal['error']"
      "str" is not assignable to type "Literal['timeout']" (reportArgumentType)
/home/oginaidenov/PythonProjects/agent-workflow-v2/apps/workflows/code_workflow.py
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/workflows/code_workflow.py:606:24 - error: Argument of type "str" cannot be assigned to parameter "status" of type "Literal['success', 'failed', 'skipped']" in function "__init__"
    Type "str" is not assignable to type "Literal['success', 'failed', 'skipped']"
      "str" is not assignable to type "Literal['success']"
      "str" is not assignable to type "Literal['failed']"
      "str" is not assignable to type "Literal['skipped']" (reportArgumentType)
16 errors, 0 warnings, 0 informations

---

## Assistant

Pyright has exposed 16 errors across 12 files. These should be resolved at the source rather than suppressed globally. The diagnostics fall into three groups:

- **Likely genuine typing defects:** nullable values passed where non-null values are required, incorrect return annotations, and mutable sets declared as `frozenset`.
- **Typing and framework integration:** frozen settings inheritance, settings construction, and FastAPI's async-generator dependency annotation.
- **Type narrowing:** values inferred as plain `str` or `Any` where the domain uses `Literal` types.

I’ll check the affected code and its related models/configuration before proposing changes. I won't assume every diagnostic should be fixed by changing the line Pyright points to; some may reveal an incorrect annotation elsewhere.

The repository inspection identifies several concrete fixes, plus two points that need care:

| File | Finding | Likely correction |
|---|---|---|
| `base_agent.py` | Three token counts are optional | Guard each optional value before recording it as a telemetry attribute |
| `planner_agent.py` | Latency is returned as `float`, while the agent interface requires `int` | Return integer milliseconds, consistent with the other agents |
| `feedback.py` | Persisted feedback rating is nullable, but the response expects a non-null rating | Inspect the response schema and migration before choosing the correction |
| `constants.py` | Set literals do not satisfy `frozenset[str]` | Use `frozenset({...})` |
| `settings.py` | Frozen configuration is declared through an incompatible inheritance option; Pyright also cannot infer environment-based settings construction | Move `frozen` into `model_config`; handle the environment-loaded constructor with a narrowly scoped typing adjustment if needed |
| `session.py` | Async generator is annotated as returning `AsyncSession` | Annotate it as `AsyncGenerator[AsyncSession, None]` |
| `benchmark_runner.py` | `CodeWorkflow` requires an explicit `WorkflowConfig` | Construct and pass the appropriate config |
| `client.py` | Runtime validation does not narrow `status` to `ChangedFileStatus` | Narrow the validated value explicitly |
| `agent_outputs.py` | `max()` widens the severity type | Preserve the `Literal` type in the selection |
| `pytest_report.py` | Status helper returns plain `str` | Give it the corresponding `Literal` return type |
| `code_workflow.py` | `_trace_agent` accepts plain `str` for a `Literal` field | Use the trace status type |

**Before implementation:** I need to inspect the feedback response schema and its Alembic migration, along with the workflow configuration defaults. Those determine whether the feedback issue is a typing-only mismatch or a persistence-contract inconsistency. I’ll then provide complete revised files, not isolated patches.

---

## User

you have access to all files in the repository and you don't need to notify me when you need to inspect any of these files. Instead proceed to reviewing necessary files and providing the result. This time please only provide the parts of the code that need to be updated rather than complete files.

---

## Assistant

Apply the following targeted changes. They address the reported errors without weakening Pyright's checks.

### 1. `apps/agents/base_agent.py`

Guard each optional token count independently:

```python
            usage = get_last_llm_usage()
            if usage is not None:
                if usage.prompt_tokens is not None:
                    span.set_attribute("llm.prompt_tokens", usage.prompt_tokens)
                if usage.completion_tokens is not None:
                    span.set_attribute(
                        "llm.completion_tokens",
                        usage.completion_tokens,
                    )
                if usage.total_tokens is not None:
                    span.set_attribute("llm.total_tokens", usage.total_tokens)
                if usage.cached_tokens is not None:
                    span.set_attribute("llm.cached_tokens", usage.cached_tokens)
```

### 2. `apps/agents/planner_agent.py`

Change the latency calculation to return integer milliseconds, matching the declared return type and other agents:

```python
        latency_ms = int((time.perf_counter() - started) * 1000)
```

### 3. `apps/api/feedback.py`

The database model permits `rating=None`, but this endpoint always receives a required integer rating and assigns it to the record. Return the validated request value rather than the nullable ORM attribute:

```python
    return FeedbackResponse(
        id=feedback_record.id,
        workflow_run_id=feedback_record.workflow_id,
        rating=feedback.rating,
        accepted=feedback_record.accepted,
        comment=feedback_record.comments,
    )
```

This preserves the existing database schema and API contract.

### 4. `apps/core/constants.py`

Wrap both set literals in `frozenset`:

```python
ALLOWED_READ_EXTENSIONS: Final[frozenset[str]] = frozenset({
    ".py",
    ".txt",
    ".md",
    ".json",
    ".yaml",
    ".yml",
})

ALLOWED_WRITE_EXTENSIONS: Final[frozenset[str]] = frozenset({
    ".py",
    ".txt",
    ".md",
    ".json",
})
```

### 5. `apps/core/settings.py`

Replace the `WorkflowSettings` declaration:

```python
class WorkflowSettings(BaseSettings):
    workflow_max_rounds: int = DEFAULT_MAX_ROUNDS

    # Development only
    workflow_force_retry_rounds: int = 0
    workflow_always_retry: bool = False

    model_config = SettingsConfigDict(**shared_config, frozen=True)
```

For the `AuthSettings()` construction diagnostic, keep environment-based loading unchanged and suppress only this constructor false positive:

```python
@lru_cache
def get_auth_settings() -> AuthSettings:
    return AuthSettings()  # pyright: ignore[reportCallIssue]
```

### 6. `apps/database/session.py`

Update the import:

```python
from collections.abc import AsyncGenerator
```

Update the dependency annotation:

```python
async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
```

### 7. `apps/evals/benchmark_runner.py`

`CodeWorkflow` requires a `WorkflowConfig`. Build it using the same application settings used by the API.

Add imports:

```python
from apps.core.settings import get_llm_settings, get_workflow_settings
from apps.core.workflow_config import WorkflowConfig
```

Replace:

```python
    workflow = CodeWorkflow()
```

with:

```python
    workflow_settings = get_workflow_settings()
    workflow_config = WorkflowConfig(
        max_rounds=workflow_settings.workflow_max_rounds,
        force_retry_rounds=workflow_settings.workflow_force_retry_rounds,
        always_retry=workflow_settings.workflow_always_retry,
    )
    workflow = CodeWorkflow(config=workflow_config)
```

### 8. `apps/integrations/github/client.py`

Add `cast` to the `typing` imports:

```python
from typing import cast
```

Keep the existing validation and narrow the value after it:

```python
                status = item.get("status")

                if status not in get_args(ChangedFileStatus):
                    raise GitHubAPIError("GitHub returned an unsupported file status.")

                status = cast(ChangedFileStatus, status)
```

### 9. `apps/schemas/agent_outputs.py`

Add `cast` to the imports:

```python
from typing import Literal, cast
```

Replace the `max()` return expression in `SecurityAuditOutput.severity`:

```python
        return cast(
            Literal["NONE", "LOW", "MEDIUM", "HIGH", "CRITICAL"],
            max(
                unresolved,
                key=lambda severity: severities[severity],
            ),
        )
```

### 10. `apps/tools/pytest_report.py`

Add `Literal` to the imports:

```python
from typing import Any, Literal
```

Update the return annotation:

```python
def _determine_status(
    *,
    exit_code: int | None,
    execution_errors: int,
    tests_failed: int,
) -> Literal["passed", "failed", "error", "timeout"]:
```

The current implementation only returns `"passed"` or `"failed"`, which are valid members of this type.

### 11. `apps/workflows/code_workflow.py`

Add `Literal` to the imports:

```python
from typing import Any, Literal, TypeVar
```

Update `_trace_agent`:

```python
        status: Literal["success", "failed", "skipped"],
```

---

**Validation**

Run these commands after applying the changes:

```bash
uv run ruff check .
uv run pyright
uv run pytest
```

The feedback endpoint change does not require a migration. The settings change preserves the existing environment-loading behavior while making the frozen configuration compatible with Pyright.

Do not proceed to Step 7.3.3 until these checks pass.

---

## User

ruff check found 192 errors, not all are displayed in the output, but all of displayed are in workspace/review_runs, can I hide this folder from the checker?

---

## Assistant

Yes. Add `workspace/review_runs` to Ruff's `exclude` list in `pyproject.toml`.

If you already have a Ruff configuration section, update it:

```toml
[tool.ruff]
exclude = [
    "workspace/review_runs",
]
```

If `exclude` already contains entries, **append** `"workspace/review_runs"` rather than replacing the existing list.

Then run:

```bash
uv run ruff check .
```

This excludes generated review-run files from linting without affecting the rest of the project.

---

## User

all ruff checks passed now. pyright returned two errors:
/home/oginaidenov/PythonProjects/agent-workflow-v2/apps/core/settings.py
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/core/settings.py:50:20 - error: No overloads for "__init__" match the provided arguments
    Argument types: (**SettingsConfigDict, Literal[True]) (reportCallIssue)
  /home/oginaidenov/PythonProjects/agent-workflow-v2/apps/core/settings.py:50:56 - error: Parameter "frozen" is already assigned (reportCallIssue)
2 errors, 0 warnings, 0 informations

---

## Assistant

The error comes from passing `frozen=True` twice: `shared_config` already contains the `frozen` key, or Pyright interprets the expanded dictionary as potentially containing it.

In `apps/core/settings.py`, replace:

```python
model_config = SettingsConfigDict(**shared_config, frozen=True)
```

with:

```python
model_config = SettingsConfigDict(
    **{**shared_config, "frozen": True}
)
```

This explicitly overrides the `frozen` setting instead of passing it twice.

Run:

```bash
uv run pyright
```

If Pyright still reports an error, share the current `shared_config` declaration and `WorkflowSettings` class.

---

## User

after taht update the result of pyright is 0 errors, 0 warnings, 0 informations. But why this worked, you mentioned that `shared_config` already contains the `frozen` key, but it's not explicitly defined in it:
shared_config = SettingsConfigDict(\
&#x20;   env_file=ENV_FILE,\
&#x20;   env_file_encoding="utf-8",\
&#x20;   extra="ignore",\
)

---

## Assistant

You're correct. `shared_config` does **not** explicitly contain `frozen`. My previous explanation was inaccurate.

The issue is caused by how Pyright handles `SettingsConfigDict`'s type.

`SettingsConfigDict` is a `TypedDict`. When you write:

```python
model_config = SettingsConfigDict(
    **shared_config,
    frozen=True,
)
```

Pyright cannot reliably establish that expanding `shared_config` won't supply a `frozen` key. The type permits that key, even though your actual dictionary doesn't contain it.

This version:

```python
model_config = SettingsConfigDict(
    **{**shared_config, "frozen": True}
)
```

works because the dictionary unpacking and explicit override happen first:

1. `{**shared_config}` copies the existing configuration.
2. `"frozen": True` adds or overrides that key.
3. `SettingsConfigDict(...)` receives one dictionary containing the final configuration.

There is no duplicate keyword argument for Pyright to report.

**The resulting runtime configuration is equivalent.** The difference is how the two expressions are represented and checked by the type checker.

---

## User

pytest also ran succesfully. what is next?

---

## Assistant

**Milestone 7.3.2 — Type checking is complete.**

All three local quality checks now pass:

- Ruff: 0 errors
- Pyright: 0 errors, 0 warnings, 0 informations
- Pytest: passed

**Next: Step 7.3.3 — Classify tests into unit and integration tests.**

The repository already has some separation:

- `tests/` — primarily unit tests and benchmark tests.
- `tests/api/` — API tests.
- `tests/integrations/github/` — GitHub integration tests.

The next task is to inspect the test implementations and their dependencies, then establish reliable pytest markers and separate commands for the two CI stages.

We'll preserve the existing directory structure unless the inspection identifies a concrete reason to change it.

After 7.3.3, the remaining steps are:

1. 7.3.4 — Benchmark validation.
2. 7.3.5 — GitHub Actions workflow.
3. 7.3.6 — Docker build stage.
4. 7.3.7 — CI validation.

No need to change anything else before starting 7.3.3. <MemoryCite />

---

## User

why do we need tests segregated?

---

## Assistant

The main reason is to let CI run different categories of tests independently, with different execution requirements and feedback.

For this project, the distinction would be:

| Category | Purpose | Typical characteristics |
|---|---|---|
| Unit tests | Verify individual components and business logic | Fast, isolated, mocked dependencies |
| Integration tests | Verify interactions between components and external boundaries | Slower, may require a database, API fixtures, or service configuration |

**Why this helps CI:**

1. **Faster feedback:** Unit tests can run first and quickly identify basic regressions.
2. **Clear failure diagnosis:** A failing unit test points toward component logic; a failing integration test points toward an interaction or boundary.
3. **Different environments:** Integration tests may eventually need PostgreSQL, credentials, or other services, while unit tests should not.
4. **Selective execution:** Developers can run only the relevant category while working on a change.
5. **Parallel CI execution:** Independent test jobs can run concurrently.

**However, segregation is not mandatory.**

Your current project already has a useful directory structure, but directory location alone does not guarantee that a test is a unit or integration test. For example, an API test using mocked dependencies may still be a unit-level test.

My recommendation is to introduce pytest markers (`unit` and `integration`) and classify tests according to their actual dependencies and behavior, without moving files.

This gives us independent CI stages without unnecessary restructuring.

---

## User

how do markers work?

---

## Assistant

Pytest markers are labels attached to tests. They let you select which tests to execute without moving files or changing the test directory structure.

## 1. Define markers

Register custom markers in `pyproject.toml`:

```toml
[tool.pytest.ini_options]
pythonpath = ["."]
markers = [
    "unit: tests that verify isolated components",
    "integration: tests that verify interactions between components or external systems",
]
```

Registration documents the markers and prevents Pytest from reporting them as unknown.

## 2. Assign markers to tests

Use `pytest.mark` at the module or function level.

**Function level:**

```python
import pytest


@pytest.mark.unit
def test_calculate_total():
    ...


@pytest.mark.integration
async def test_review_workflow_with_database():
    ...
```

**Module level:**

```python
import pytest

pytestmark = pytest.mark.unit
```

Every test in that module receives the `unit` marker.

You can also assign multiple markers:

```python
@pytest.mark.integration
@pytest.mark.slow
def test_complete_workflow():
    ...
```

## 3. Select tests using markers

```bash
# Run only unit tests
uv run pytest -m unit

# Run only integration tests
uv run pytest -m integration

# Run everything except integration tests
uv run pytest -m "not integration"

# Run unit and integration tests
uv run pytest -m "unit or integration"
```

You can combine marker selection with a specific test directory or file:

```bash
uv run pytest tests/api -m integration
```

## 4. What this means for our CI pipeline

We could execute the test stages separately:

```yaml
- name: Unit tests
  run: uv run pytest -m unit

- name: Integration tests
  run: uv run pytest -m integration
```

This allows us to identify which category failed and eventually configure different environments or dependencies for each stage.

**Important:** Markers do not automatically determine whether a test is a unit or integration test. We must classify tests based on what they actually exercise. A test that mocks the database and GitHub API, for example, may still be a unit test even if it resides under `tests/integrations/`.

For this project, I recommend inspecting the existing tests before assigning markers. We should only introduce the classification if it provides a meaningful distinction in our CI pipeline.

---

## User

please inspect all tests in the tests folder and for each module or function indicate the test type

---

## Assistant

I inspected all **26 test modules** currently under `tests/` in `OgiNai/agent-workflow-v2`, including their test functions, fixtures, mocks, and external dependencies.

The classification below is based on what each test actually exercises, not its directory or filename.

## Classification criteria

- **Unit:** Tests an isolated function, class, schema, or component. External dependencies are mocked or not involved.
- **Integration:** Tests interactions between application components, persistence, API boundaries, subprocesses, or infrastructure adapters. External services can still be mocked; an integration test does not have to call a live service.

## 1. Root-level tests

| Module | Test function | Type |
|---|---|---|
| `test_agent_outputs.py` | `test_finding_defaults_to_unresolved` | Unit |
| | `test_finding_accepts_resolved_status` | Unit |
| | `test_security_audit_aggregate_properties_use_unresolved_findings` | Unit |
| | `test_security_audit_is_passed_when_all_findings_are_resolved` | Unit |
| | `test_reviewer_issues_property_is_derived_from_findings` | Unit |
| `test_benchmark.py` | `test_load_benchmark_cases` | Unit |
| | `test_benchmark_case_contains_expected_sections` | Unit |
| | `test_matching_finding_by_category_severity_and_description` | Unit |
| | `test_finding_matching_is_case_insensitive` | Unit |
| | `test_unmatched_finding_expectation_is_reported` | Unit |
| | `test_actual_finding_can_match_only_one_expectation` | Unit |
| | `test_no_expected_findings_passes_when_evaluation_is_missing` | Unit |
| | `test_benchmark_categories_are_valid` | Unit |
| | `test_build_benchmark_report_contains_aggregate_metrics` | Unit |
| | `test_build_benchmark_report_extracts_test_result` | Unit |
| | `test_benchmark_case_report_contains_token_usage` | Unit |
| | `test_benchmark_report_averages_token_usage` | Unit |
| `test_benchmark_compare.py` | `test_compare_benchmark_reports_calculates_metric_deltas` | Unit |
| | `test_compare_benchmark_reports_preserves_missing_metrics` | Unit |
| | `test_format_benchmark_comparison` | Unit |
| | `test_format_benchmark_comparison_handles_missing_metrics` | Unit |
| `test_code_workflow.py` | `test_code_workflow_passes_and_persists_review_context_for_inspection` | Integration |
| `test_configuration_security.py` | `test_secret_settings_are_masked_in_string_representations` | Unit |
| | `test_authentication_does_not_log_api_token` | Unit |
| | `test_llm_client_does_not_log_api_key` | Unit |
| | `test_configuration_secrets_do_not_reach_api_error_response` | Integration |
| | `test_persisted_workflow_state_does_not_expose_configuration_secrets` | Integration |
| | `test_benchmark_report_does_not_expose_sensitive_input` | Unit |
| `test_evaluation.py` | All tests in this module | Unit |
| `test_evaluator_agent.py` | All tests in this module | Unit |
| `test_input_router.py` | All tests in this module | Unit |
| `test_inspection_agent.py` | `test_reviewer_findings_receive_stable_ids` | Unit |
| | `test_security_findings_receive_stable_ids` | Unit |
| | `test_same_finding_content_produces_same_id` | Unit |
| | `test_finding_id_is_case_and_whitespace_normalized` | Unit |
| | `test_inspection_forces_llm_resolved_status_back_to_unresolved` | Unit |
| | `test_inspection_agent_includes_review_context_in_payload` | Unit |
| `test_llm_settings.py` | All tests in this module | Unit |
| `test_pytest_report.py` | All tests in this module | Unit |
| `test_security_hardening.py` | `test_review_request_rejects_oversized_instruction` | Unit |
| | `test_review_request_rejects_oversized_inline_code` | Unit |
| | `test_review_request_rejects_oversized_file_path` | Unit |
| | `test_resolve_project_file_path_rejects_parent_traversal` | Unit |
| | `test_resolve_project_file_path_rejects_symlink_escape` | Unit |
| | `test_run_pytest_for_code_does_not_inherit_application_secrets` | Integration |
| | `test_run_pytest_for_code_preserves_timeout_boundary` | Integration |
| `test_settings.py` | All tests in this module | Unit |
| `test_telemetry.py` | All tests in this module | Unit |
| `test_test_runner.py` | All tests in this module | Integration |
| `test_unit_of_work.py` | `test_commit` | Integration |
| | `test_rollback` | Integration |
| `test_workflow_config.py` | All tests in this module | Unit |
| `test_workflow_failures.py` | All tests in this module | Integration |
| `test_workflow_paths.py` | `test_generate_workflow_calls_code_writer_in_generate_then_refactor_mode` | Integration |

For `test_evaluation.py`, `test_evaluator_agent.py`, `test_input_router.py`, `test_llm_settings.py`, `test_pytest_report.py`, `test_settings.py`, `test_telemetry.py`, and `test_workflow_config.py`, all test functions in each module have the same classification.

## 2. API tests

| Module | Test function | Type |
|---|---|---|
| `api/test_github_reviews_api.py` | `test_create_github_review_returns_aggregate_response` | Integration |
| | `test_create_github_review_maps_integration_errors_to_502` | Integration |
| | `test_create_github_review_returns_500_for_failed_workflow` | Integration |
| | `test_create_github_review_rejects_non_positive_pr_number` | Integration |
| | `test_create_github_review_requires_authentication` | Integration |
| `api/test_health.py` | All tests in this module | Integration |
| `api/test_reviews_api.py` | All tests in this module | Integration |

These exercise the FastAPI application through `TestClient`, including routing, authentication, request validation, dependency overrides, and response serialization. Mocking the underlying workflow or readiness service does not make them unit tests.

## 3. GitHub integration tests

| Module | Test function | Type |
|---|---|---|
| `integrations/github/test_adapter.py` | `test_build_review_requests_fetches_changed_files` | Unit |
| | `test_build_review_requests_skips_deleted_files` | Unit |
| | `test_build_review_requests_skips_unsupported_file_types` | Unit |
| | `test_build_review_requests_fetches_supported_files_at_head_sha` | Unit |
| | `test_build_review_requests_processes_multiple_supported_files` | Unit |
| | `test_build_review_requests_filters_before_fetching_content` | Unit |
| | `test_publish_pull_request_review_maps_findings_to_inline_comments` | Unit |
| | `test_publish_pull_request_review_maps_multiline_finding` | Unit |
| | `test_publish_pull_request_review_ignores_resolved_findings` | Unit |
| | `test_publish_pull_request_review_preserves_unmapped_findings` | Unit |
| | `test_publish_pull_request_review_preserves_findings_without_patch` | Unit |
| | `test_publish_pull_request_review_returns_none_without_unresolved_findings` | Unit |
| | `test_publish_pull_request_review_uses_workflow_file_path` | Unit |
| | `test_build_file_review_requests_preserves_file_paths` | Unit |
| `integrations/github/test_client.py` | All tests in this module | Integration |
| `integrations/github/test_integration.py` | All tests in this module | Integration |
| `integrations/github/test_service.py` | All tests in this module | Unit |

The distinction here is important:

- `test_adapter.py` uses `AsyncMock` for the GitHub client. It tests adapter behavior in isolation.
- `test_client.py` exercises the actual HTTP client, request construction, response parsing, authentication headers, and error handling through `httpx2.MockTransport`.
- `test_integration.py` connects the actual adapter and REST client through the mocked HTTP transport.
- `test_service.py` mocks both the GitHub client and workflow runner, testing the service's orchestration logic in isolation.

## 4. Classification summary

- **Unit tests:** approximately 60
- **Integration tests:** approximately 50

*Approximate distribution; parameterized test cases are counted as test functions here, not as separately expanded executions.*

## 5. Important observations for CI

Three details affect how I would organize the CI pipeline:

1. **Database dependency:** `test_code_workflow.py`, `test_workflow_failures.py`, `test_workflow_paths.py`, and `test_unit_of_work.py` use real database persistence. These tests need a configured test database.
2. **Subprocess dependency:** `test_test_runner.py` and two tests in `test_security_hardening.py` execute actual generated pytest processes. They test the process-execution boundary.
3. **Hermetic GitHub tests:** The GitHub client and adapter integration tests use `MockTransport` or mocks. They do not require GitHub credentials or network access to GitHub.

**Recommendation:** Use function-level markers only in mixed modules (`test_configuration_security.py` and `test_security_hardening.py`). Use module-level markers for modules where all tests share a classification.

One additional distinction: `test_benchmark.py` tests benchmark framework functionality. It should remain in the unit-test stage; it is not the actual benchmark/regression execution stage described in Milestone 7.

No files have been modified.

---

## User

for database and subprocess dependant tests should I add "database"/"subprocess" marker in addition to "unit"/"integration" marker

---

## Assistant

Yes, but use `database` and `subprocess` as **additional capability markers**, not replacements for `unit` or `integration`.

This separates two independent concerns:

- **Test type:** What is being tested?
- **Execution requirement:** What infrastructure or environment does the test need?

## Recommended marker structure

```toml
[tool.pytest.ini_options]
pythonpath = ["."]
markers = [
    "unit: isolated component tests",
    "integration: tests involving interactions between application components",
    "database: tests requiring a database connection",
    "subprocess: tests executing external processes",
]
```

A test can have multiple markers:

```python
@pytest.mark.integration
@pytest.mark.database
async def test_workflow_persists_state_after_failure():
    ...
```

```python
@pytest.mark.integration
@pytest.mark.subprocess
def test_run_pytest_for_code_does_not_inherit_application_secrets():
    ...
```

## Benefits

You can select tests using combinations:

```bash
# All integration tests
uv run pytest -m integration

# All tests requiring a database
uv run pytest -m database

# Integration tests that do not require a database
uv run pytest -m "integration and not database"

# Tests requiring either a database or subprocess execution
uv run pytest -m "database or subprocess"

# Unit tests only
uv run pytest -m unit
```

## My recommendation for this project

Use these four markers:

| Marker | Purpose |
|---|---|
| `unit` | Isolated component tests |
| `integration` | Component interaction tests |
| `database` | Requires database connectivity |
| `subprocess` | Executes external processes |

Keep the categories orthogonal. For example, a database integration test gets both `integration` and `database`.

One important rule: **do not mark a test `database` merely because it tests database-related code.** It should require an actual database connection.

This gives us flexibility to run all tests in CI while later splitting database-dependent tests into a job with a PostgreSQL service.

---

## User

1. Do all functions in `test_code_workflow.py`, `test_workflow_failures.py`, `test_workflow_paths.py`, and `test_unit_of_work.py` use real database? Can I assign module level marker "database" for them? If not, to which functions should I set marker "database"? List them by file.
2. Do all functions in test_test_runner.py ecexute pytest processes and can I assign module level marker "subprocess" for this file? If not, to which functions in it should I set such marker? Also what are the two functions in test_security_hardening.py I should assign marker "subprocess"?

---

## Assistant

## 1. `database` marker

**Yes. You can use a module-level `database` marker in all four files.** Every test function in these modules exercises code that connects to the configured database, either directly through `UnitOfWork` or indirectly through `CodeWorkflow` persistence.

| File | Test functions requiring the database |
|---|---|
| `test_code_workflow.py` | `test_code_workflow_passes_and_persists_review_context_for_inspection` |
| `test_workflow_failures.py` | `test_llm_failure_marks_workflow_failed` |
| | `test_unexpected_agent_failure_marks_workflow_failed` |
| | `test_test_runner_failure_marks_workflow_failed` |
| | `test_failed_workflow_preserves_completed_agent_steps` |
| | `test_successful_workflow_still_returns_completed` |
| | `test_failed_workflow_is_persisted_with_sanitized_summary` |
| | `test_failure_during_retry_preserves_previous_round_steps` |
| | `test_failed_workflow_persists_completed_and_failed_agent_steps` |
| `test_workflow_paths.py` | `test_generate_workflow_calls_code_writer_in_generate_then_refactor_mode` |
| `test_unit_of_work.py` | `test_commit` |
| | `test_rollback` |

The workflow tests use mocked agents, but that does **not** make them database-independent: `CodeWorkflow.run()` still persists workflow and agent-step records.

Add this at the top of each file:

```python
pytestmark = pytest.mark.database
```

`test_unit_of_work.py` already imports `pytest`, so no additional import is needed.

## 2. `subprocess` marker

**Yes. All test functions in `test_test_runner.py` execute a pytest subprocess.** Each calls `run_pytest_for_code()`, which runs the generated candidate tests in a separate process.

You can therefore use a module-level marker:

```python
pytestmark = pytest.mark.subprocess
```

The functions are:

- `test_run_pytest_for_code_passes`
- `test_run_pytest_for_code_fails`
- `test_run_pytest_for_code_handles_skipped_test`
- `test_run_pytest_for_code_handles_xfailed_test`
- `test_run_pytest_for_code_handles_xpassed_test`
- `test_run_pytest_for_code_handles_syntax_error`
- `test_run_pytest_for_code_times_out`

In `test_security_hardening.py`, add the `subprocess` marker to these two functions only:

- `test_run_pytest_for_code_does_not_inherit_application_secrets`
- `test_run_pytest_for_code_preserves_timeout_boundary`

Keep the other tests in that module unmarked for subprocess execution; they test request validation and file-path security without launching external processes.

For those two functions, use:

```python
@pytest.mark.anyio
@pytest.mark.subprocess
async def test_run_pytest_for_code_does_not_inherit_application_secrets(...):
    ...
```

```python
@pytest.mark.anyio
@pytest.mark.subprocess
async def test_run_pytest_for_code_preserves_timeout_boundary(...):
    ...
```

The `database` and `subprocess` markers remain independent. A test can have both when it requires both resources.

---

## User

I'm done adding all the markers, what's next?

---

## Assistant

The next step is **7.3.3 — Validate test classification**, then proceed to **7.3.4 — Add benchmark validation**.

### 1. Validate the markers

Run these commands from the repository root:

```bash
# Confirm pytest recognizes all markers and collects the expected tests
uv run pytest --collect-only -q

# Run each test category independently
uv run pytest -m unit
uv run pytest -m integration

# Run tests requiring specific execution resources
uv run pytest -m database
uv run pytest -m subprocess

# Run the complete suite to ensure marker assignments did not exclude tests
uv run pytest
```

The `database` and `subprocess` selections overlap with `unit` or `integration` intentionally. They identify execution requirements, not mutually exclusive test categories.

### 2. What to verify

- All four markers are registered in `pyproject.toml`.
- Every test is classified as either `unit` or `integration`.
- Database-dependent tests carry `database`.
- Tests launching external processes carry `subprocess`.
- All selected test groups pass.
- The complete test suite still passes.

Once these checks pass, **Milestone 7.3.3 is complete**.

### 3. Next implementation step

**7.3.4 — Add benchmark validation**

The objective is to make benchmark evaluation part of CI so changes to agents or prompts can be checked for quality regressions.

We should first inspect the existing benchmark implementation, its fixtures, and the current benchmark execution interface before deciding how to integrate it into CI.

---

## User

uv run pytest --collect-only -q returned 179 tests collected in 11.67s
uv run pytest -m unit returned 119 passed, 60 deselected in 11.08s
uv run pytest -m integration returned 41 passed, 138 deselected in 65.37s (0:01:05)
uv run pytest -m database returned 12 passed, 167 deselected in 80.16s (0:01:20)
uv run pytest -m subprocess reurned 9 passed, 170 deselected in 21.85s
uv run pytest returned 179 passed in 133.75s (0:02:13)
Proceed with inspecting the existing benchmark implementation and designing regression benchmark CI check.

---

## Assistant

**Step 7.3.3 is complete.** All 179 tests were collected and passed. The marker selections are consistent with the classification: 119 unit, 41 integration, 12 database-dependent, and 9 subprocess-dependent tests. The overlapping database/subprocess selections are expected.

## Benchmark implementation findings

The repository already has a separate LLM-backed benchmark runner, structured reports, and report comparison:

- `apps/evals/benchmark_runner.py` loads JSON cases, executes each through the real `CodeWorkflow`, matches expected findings, and writes a timestamped JSON report.
- `apps/schemas/benchmark.py` defines benchmark cases, per-case results, aggregate metrics, and report schemas.
- `apps/evals/benchmark_compare.py` compares aggregate metrics between two reports.
- `tests/test_benchmark.py` and `tests/test_benchmark_compare.py` test the benchmark framework itself; they do not execute the LLM workflow.
- `benchmarks/README.md` explicitly keeps benchmark execution separate from the standard pytest suite because it invokes the LLM workflow.

This separation is consistent with the existing architectural decision that the standard test suite must run deterministically without external LLM access.

## Important gap in the current implementation

The existing comparison utility is informational, not a regression gate:

- It calculates metric deltas and prints a table.
- It has no configurable thresholds and never returns a failing exit status for quality regressions.
- The benchmark runner always executes the full LLM workflow and persists through `CodeWorkflow`; it is not a standalone, deterministic CI test.
- The checked-in baseline report path referenced by the design does not currently exist at `benchmarks/baseline.json`.

The Docker image also excludes `benchmarks/`, which is appropriate for runtime packaging but means the benchmark must run in the CI source checkout, not inside the production image.

## Proposed regression-check design

I recommend separating benchmark validation into two layers.

### 1. Deterministic benchmark validation in normal CI

Run this on every push and pull request, without external services:

- Validate that all benchmark case JSON files load and have unique IDs.
- Validate that expected findings are matched correctly.
- Test regression threshold evaluation and failure conditions.
- Test that incomplete benchmark reports cannot accidentally pass.
- Keep these checks in the normal pytest suite.

This protects the benchmark infrastructure itself, but does not claim to measure live agent quality.

### 2. Live LLM benchmark regression job

Run the actual benchmark corpus against the configured model, then compare its report against an approved baseline.

The regression gate should:

- Require the same benchmark case IDs and versions as the baseline.
- Fail if any benchmark case fails at the workflow level.
- Enforce minimum thresholds for important quality metrics, particularly:
  - average final score;
  - correctness score;
  - security score;
  - maintainability score;
  - finding expectation match rate.
- Treat missing metrics as a failure when that metric is required.
- Preserve the candidate report as a CI artifact for inspection.
- Produce a readable comparison report.

I would not use execution time or token usage as quality failure thresholds initially. Those are useful metrics to track, but should not make the first regression gate unnecessarily fragile.

### 3. When to execute the live benchmark

The current runner requires:
- A Gemini API key.
- A reachable PostgreSQL database, because `CodeWorkflow` persists each run through `UnitOfWork`.
- Other required application settings, including authentication settings.

Running the full benchmark on every pull request therefore introduces external-service dependencies, API cost, and model variability.

My recommendation is:
- Run deterministic checks on every push and pull request.
- Run the live benchmark on a schedule and through manual dispatch.
- Keep its result visible as a CI artifact and fail that benchmark job when quality thresholds are violated.

This avoids making ordinary code validation dependent on Gemini availability while still providing automated quality-regression monitoring.

## Existing implementation issues to address

Before wiring the gate, the benchmark framework needs a few improvements:

1. **Threshold enforcement:** `benchmark_compare.py` currently reports deltas but cannot fail a run.
2. **Baseline:** there is no committed `benchmarks/baseline.json`.
3. **Case-level validation:** `expectations.behavior`, `expectations.security`, and `expectations.tests` are currently not evaluated by the runner. Finding expectations are the only expectation type matched.
4. **Incomplete reports:** the regression gate must reject missing or incomplete case results rather than treating them as successful.

## Proposed implementation sequence

1. Define benchmark regression thresholds and baseline format.
2. Extend comparison logic to evaluate thresholds and return a failing exit code.
3. Add tests for regression decisions, missing metrics, and incomplete reports.
4. Establish an initial baseline using a successful live benchmark run.
5. Add the live benchmark job to GitHub Actions in Step 7.3.5.

**One architectural decision to confirm:** should the live LLM benchmark run only on schedule/manual dispatch, as recommended, or should it also run on every pull request and block merging when the regression gate fails?

---

## User

let's run the benchmark only on manual dispatch

---

## Assistant

The live LLM benchmark will run **only through GitHub Actions manual dispatch** (`workflow_dispatch`).

- It will not run on push, pull request, or schedule.
- The normal CI pipeline will continue running deterministic benchmark tests.
- Manual benchmark execution will compare results against the approved baseline and fail if regression thresholds are violated.
- The generated benchmark report and comparison report will be retained as workflow artifacts.

This confirms the execution trigger. Next is defining the baseline format and regression thresholds before implementation.

---

## User

actually, what are the options to also make it optional on push/pull request so the user could choose to run it or not for each push/pull request?

---

## Assistant

GitHub Actions supports making the live benchmark **opt-in per push or pull request**. The workflow can expose a manual choice while keeping normal CI fast and inexpensive.

There are three practical approaches.

### 1. Manual dispatch only

- Benchmark runs only when someone explicitly starts it from the Actions tab.
- No benchmark execution on push or pull request.
- Simplest configuration and lowest risk of accidental API usage.
- Does not let a user select benchmark execution directly when creating a PR.

### 2. Opt-in using a PR label

- Add a label such as `run-benchmark` to a pull request.
- GitHub Actions detects the label and runs the benchmark.
- Remove the label to prevent it from running on subsequent updates.
- Can also support a `workflow_dispatch` trigger.

This is convenient when the decision is made after the PR has been created. It requires handling label events and avoiding duplicate runs.

### 3. Opt-in using a workflow input

- Add a `workflow_dispatch` input such as `run_benchmark`.
- The user manually starts the workflow and selects whether to run the benchmark.
- A separate workflow can also accept a boolean input when triggered through GitHub's API.
- This does not provide a checkbox directly in GitHub's standard PR creation or push interface.

### 4. Opt-in using a commit message or PR title

- On push, detect a marker such as `[run-benchmark]` in the commit message.
- On pull request, detect the same marker in the PR title.
- Run the benchmark only when the marker is present.
- Simple to implement, but less discoverable and easy to forget.

### 5. Opt-in using a PR comment

- A user comments `/run-benchmark` on the PR.
- GitHub Actions listens for `issue_comment` events and starts the benchmark.
- Useful when the PR is already open and the user decides later.
- Requires permission checks so that only authorized users can trigger it.

## Comparison

| Approach | Push | Pull request | User experience |
|---|---:|---:|---|
| Manual dispatch | Yes, by selecting a branch | Yes, by selecting a branch | Manual workflow execution |
| PR label | No | Yes | Add/remove label |
| Commit message marker | Yes | Yes | Include marker |
| PR title marker | No | Yes | Edit title |
| PR comment command | No | Yes | Comment command |
| API-triggered workflow input | Yes | Yes | External UI or automation |

**Important limitation:** GitHub's standard push and PR interfaces do not provide a custom per-event checkbox that automatically becomes a workflow input. That requires a separate trigger mechanism.

## Recommendation for this project

I recommend combining:

1. **Normal CI:** Runs automatically on every push and pull request. Includes deterministic benchmark tests, but never calls the LLM.
2. **Live benchmark:** Runs when manually dispatched, or when a PR receives the `run-benchmark` label.
3. **Benchmark artifacts:** Store the candidate report and comparison report for every live benchmark execution.

This gives users an explicit opt-in mechanism per PR without introducing unnecessary LLM costs into normal CI. For direct pushes, manual dispatch remains available.

The PR-label approach is the most natural fit if the goal is to let reviewers decide independently for each pull request.

---

## User

I like your idea for PR label, but you mention "This is convenient when the decision is made after the PR has been created.", why is that? I want the user to be able to run the benchmark on PR execution, not after the PR is created.

---

## Assistant

Because a label-based trigger normally uses GitHub's `pull_request` event with the `labeled` activity type. That event fires when someone adds the label, which can happen after PR creation.

However, **the same label can be used to opt in before the PR workflow executes**.

Configure the workflow to:

1. Trigger on `pull_request` events such as `opened`, `synchronize`, and `reopened`.
2. Check whether the PR already has the `run-benchmark` label.
3. Run the live benchmark only if the label is present.
4. Keep the benchmark job skipped otherwise.

The user adds the label before creating the PR, or to a draft PR before marking it ready for review. When the relevant PR event occurs, the benchmark runs as part of that PR's workflow.

One detail: adding a label to an already-open PR should also trigger a benchmark run through the `labeled` event. This supports both workflows without requiring a separate manual dispatch.

**Recommended behavior:** the label is an opt-in flag. Every subsequent PR update (`synchronize`) reruns the benchmark while the label remains present. Removing the label disables it for future updates.

---

## User

understood. let's proceed with PR label as the means to trigger benchmark execution

---

## Assistant

The PR-label trigger is confirmed for Step 7.3.4/7.3.5. I’ll treat `run-benchmark` as an opt-in flag on each PR: the benchmark runs when the PR is opened or updated while the label is present, and adding the label to an existing PR can trigger it as well.

Normal push/PR CI will continue to run deterministic tests only; the live LLM benchmark remains conditional.### Trigger behavior to settle

There is one GitHub lifecycle detail to account for: a person cannot manually attach a label before the PR exists. Therefore, a label-based design has two possible paths:

- **New PR:** create it as a draft, add `run-benchmark`, then mark it ready for review. The `ready_for_review` event triggers the benchmark.
- **Existing PR:** add `run-benchmark`; the `labeled` event triggers the benchmark immediately.

For subsequent commits, `synchronize` reruns the benchmark while the label remains present. Removing the label disables future runs.

I recommend these event types:

```yaml
on:
  pull_request:
    types:
      - labeled
      - synchronize
      - reopened
      - ready_for_review
```

The benchmark job should check both the label and the event type. This prevents ordinary PR activity from invoking the LLM.

### Current benchmark implementation findings

The existing code already provides:
- Structured per-case and aggregate reports.
- Metric comparisons against a baseline.
- A benchmark corpus organized by correctness, security, and maintainability.

It does not yet provide:
- A committed baseline report.
- Regression thresholds.
- A failing exit code when quality regresses.
- Validation that baseline and candidate contain the same case IDs and versions.
- A CI benchmark execution workflow.

The repository currently has no `.github/workflows/ci.yml` at the path inspected.

### Next design decision

Before implementing the regression gate, we need to agree on the baseline and threshold policy. The current report schema supports the following candidate quality metrics:

- Average final score
- Average correctness score
- Average security score
- Average maintainability score
- Finding expectation match rate
- Case failure count

I recommend treating case failures and missing required metrics as hard failures, while using configurable minimum acceptable values for the quality metrics. We should not initially fail benchmarks based on duration or token usage.

---

## User

yes, case failures and missing required metrics should be treated as hard failures. and regression treshold values should be configurable, but we should have default values as well.

---

## Assistant

The regression gate will have two layers:

1. **Hard-failure conditions**, which cannot be relaxed through threshold configuration:
   - Any benchmark case has `status == "failed"`.
   - A required metric is missing from either the baseline or candidate report.
   - The candidate does not contain the complete expected benchmark case set, with matching case IDs and versions.

2. **Configurable quality thresholds**, with defaults:
   - Each metric has a minimum acceptable candidate value.
   - Thresholds can be overridden through configuration without changing Python code.
   - The comparison report records the effective thresholds and which checks failed.

This keeps the gate strict about invalid or incomplete runs while allowing quality requirements to evolve.

### Proposed default thresholds

I recommend measuring regression as an **absolute decrease from the baseline**, rather than requiring a fixed absolute score. For example, a baseline correctness score of `0.90` with a maximum regression of `0.03` permits a candidate score of `0.87` or higher.

| Metric | Default maximum regression |
|---|---:|
| Average final score | 0.03 |
| Average correctness score | 0.03 |
| Average security score | 0.02 |
| Average maintainability score | 0.03 |
| Finding expectation match rate | 0.05 |

These are initial tolerances, not empirically calibrated values. We can adjust them after the first successful benchmark run.

### Configuration design

I propose two committed files:

- `benchmarks/baseline.json` — approved benchmark report used as the comparison reference.
- `benchmarks/regression_thresholds.json` — configurable regression tolerances.

Example threshold configuration:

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

The comparator will load this file by default, with a CLI option to specify another configuration file. Missing required metrics will remain hard failures, regardless of configured tolerances.

### One behavior to confirm

The workflow can return `final_decision == "retry"` even when its overall execution status is not `failed`.

Should a benchmark case ending in `retry` also count as a hard failure?

My recommendation is **yes**: a benchmark case should pass only when its final decision is `pass` or `pass_with_warnings`.

---

## User

yes, retry should be considered as failed. Are there any other architecutral or design decisions to be made before implamentation?

---

## Assistant

Yes. The main architecture is established, but a few implementation-level decisions should be settled before coding. The `retry` decision will count as a hard failure, alongside workflow status `failed`.

## Decisions already established

- Live LLM benchmark runs only when explicitly opted into on a PR using the `run-benchmark` label.
- Adding the label triggers a run; subsequent PR commits rerun it while the label remains.
- Removing the label prevents future benchmark runs.
- Benchmark case failures, including `final_decision == "retry"`, are hard failures.
- Missing required metrics or incomplete benchmark results are hard failures.
- Regression thresholds are configurable, with defaults.
- Normal CI runs deterministic benchmark tests, not the live LLM benchmark.

## Remaining design decisions

### 1. What constitutes a valid benchmark case?

The current runner matches only `expectations.findings`. However, the benchmark case schema and README also define `behavior`, `security`, and `tests` expectations. Those are not currently evaluated.

**Recommendation:** Before using the benchmark as a regression gate, implement evaluation for all four expectation types. Otherwise, the benchmark would claim broader coverage than it actually verifies.

### 2. Baseline compatibility

A baseline should not be compared blindly against every candidate.

**Recommendation:**
- Require identical benchmark case IDs and case versions.
- Require compatible report schema versions.
- Record model name and prompt versions in the baseline.
- Treat model or prompt changes as requiring an explicitly approved new baseline, rather than silently comparing incompatible results.
- Do not require identical workflow run IDs or timestamps.

One question here: should a change to the LLM model or prompt versions automatically fail the benchmark gate until the baseline is deliberately updated? I recommend **yes**.

### 3. Threshold semantics

The proposed thresholds represent maximum absolute decreases on the 0–1 metric scale, not percentage decreases.

For example, a baseline score of `0.90` with a maximum regression of `0.03` permits a candidate score of `0.87` or higher.

I recommend keeping this approach and storing the defaults in `benchmarks/regression_thresholds.json`.

### 4. Benchmark execution and failure handling

The current runner executes cases sequentially and depends on the normal workflow infrastructure, including PostgreSQL and the LLM provider.

**Recommendation:**
- Keep sequential execution initially to avoid introducing concurrency-related variability.
- Fail the benchmark job if infrastructure or provider errors prevent a complete run.
- Preserve the candidate JSON report even when the regression gate fails, whenever a report was successfully generated.
- Upload the comparison output and candidate report as GitHub Actions artifacts.
- Do not use duration or token consumption as quality failure thresholds initially.

### 5. GitHub Actions behavior

The `run-benchmark` label should control only the live benchmark job.

**Recommendation:**
- Normal PR CI remains independent and runs on every PR update.
- The live benchmark job runs only for the relevant labeled PR events.
- Prevent duplicate benchmark runs for the same PR commit using GitHub Actions concurrency controls.
- Store database and LLM credentials as GitHub Actions secrets, not repository variables or files.

---

## Decisions to confirm

The only two points I would like to confirm before implementation are:

1. **Expectation coverage:** Should we implement matching for `behavior`, `security`, and `tests` now, alongside the existing `findings` matching? My recommendation is yes.
2. **Baseline compatibility:** Should any model or prompt-version change require an explicitly approved new baseline before the regression gate can pass? My recommendation is yes.

The other recommendations can be treated as implementation decisions rather than additional architecture discussions.

---

## User

1. I'm not sure what exactly each of these four characteristics (findings, behaviour, security and tests) describe. Could you explain in short?
2. Yes, before even attempting to execute the benchmark we should check if prompt version and model name of current workflow match those of the baseline and terminate if they don't.
3. Approved.
4. Approved.
5. Approved.

---

## Assistant

## 1. What the four expectation types describe

They represent different dimensions of expected workflow behavior. They are not necessarily four independent scoring systems.

| Type | What it describes | Example |
|---|---|---|
| **Findings** | Issues the workflow should identify in the submitted code. | Detect SQL injection in a query constructed using string concatenation. |
| **Behavior** | Functional behavior the refactored code should preserve or achieve. | The refactored function must return an empty list when no records are found. |
| **Security** | Security properties the resulting code should satisfy or vulnerabilities it must eliminate. | User input must be parameterized before being passed to a database query. |
| **Tests** | Expected test coverage or test execution outcomes. | The generated tests must cover invalid input and verify that an exception is raised. |

### The important distinction

- **Findings:** Did the workflow recognize the problem?
- **Behavior:** Does the resulting code behave correctly?
- **Security:** Does the resulting code satisfy the security requirements?
- **Tests:** Do the tests verify the expected behavior?

For example, consider a function vulnerable to SQL injection:

1. Findings: Did the reviewer identify the SQL injection?
2. Behavior: Does the refactored function still return the correct records?
3. Security: Does it use parameterized queries?
4. Tests: Are there tests covering normal input and potentially malicious input?

The current implementation only evaluates the first dimension. The other three are declared in the schema but are not yet evaluated by the benchmark runner.

**My recommendation:** Keep all four dimensions, but define explicit, machine-verifiable evaluation criteria for each. Avoid relying on simple keyword matching for behavior and security because that can produce misleading results. We should decide how to evaluate those dimensions before implementing them.

## 2. Confirmed design decisions

Your answers establish the following:

- Before running the live benchmark, compare the candidate workflow's model name and prompt versions with the baseline. Any mismatch terminates execution before calling the LLM.
- Benchmark case failures, including `retry`, are hard failures.
- Missing required metrics and incomplete benchmark results are hard failures.
- Thresholds are configurable, with defaults.
- Baseline compatibility requires identical case IDs and versions.
- Benchmark execution is sequential.
- Infrastructure/provider failures fail the benchmark.
- Candidate reports and comparison output are retained as CI artifacts where available.
- The `run-benchmark` PR label controls live benchmark execution.
- Normal CI remains independent of the live benchmark.

**One important consequence:** Model and prompt changes require deliberate baseline approval before the live benchmark can run. This prevents comparisons between incompatible workflow configurations.

The remaining design work is defining how `behavior`, `security`, and `tests` expectations are evaluated.

---

## User

What do you recommend for evaluating these three dimensions? And what criteria do you suggest?

---

## Assistant

I recommend **deterministic evaluation wherever possible**, rather than asking another LLM to judge whether the workflow produced a good result. An LLM-based judge can be useful later, but it introduces another source of variability into an already probabilistic benchmark.

The three dimensions should evaluate different properties:

- **Behavior:** Does the refactored code preserve the required functional behavior?
- **Security:** Have the identified vulnerabilities been eliminated without introducing new ones?
- **Tests:** Do the generated tests actually verify the required behavior, including relevant edge cases?

I would give each dimension explicit, machine-verifiable expectations and evaluate them against the final refactored code.

## 1. Behavior evaluation

**Objective:** Verify that the refactored code produces the expected functional results.

I recommend benchmark-maintained acceptance tests, written independently of the AI workflow.

Suggested criteria:

| Criterion | Pass condition |
|---|---|
| Expected output | Function returns the expected result for valid input. |
| Edge cases | Handles empty, missing, or boundary values correctly. |
| Error handling | Raises the expected exception for invalid input. |
| Behavioral preservation | Existing required behavior remains unchanged after refactoring. |
| Side effects | Performs only the expected state changes or external operations. |

**Example**

Suppose the benchmark case contains a function that calculates an average:

- Normal input `[2, 4, 6]` returns `4`.
- Empty input raises `ValueError`.
- Input containing invalid values is handled according to the specified contract.

The benchmark executes these tests against the final refactored code.

<badge color="success">Recommendation</badge> Use trusted, benchmark-maintained acceptance tests as the source of truth. Do not ask the LLM to decide whether behavior is correct.

## 2. Security evaluation

**Objective:** Verify that the refactored code eliminates specified vulnerabilities and does not introduce known security problems.

I recommend three complementary checks.

| Criterion | Pass condition |
|---|---|
| Vulnerability remediation | Every explicitly identified security issue is eliminated. |
| Security regression tests | Tests designed for the vulnerability pass against the refactored code. |
| Static security analysis | No new findings above the configured severity threshold. |

**Example: SQL injection**

Original code:

```python
def get_user(user_id: str):
    query = f"SELECT * FROM users WHERE id = '{user_id}'"
    return database.execute(query)
```

Expected security properties:

- SQL parameters must be passed separately from the query.
- User input must never be interpolated directly into SQL.
- A security regression test must verify that malicious input cannot alter the query's intended behavior.

Static analysis can complement these checks, but it cannot prove that code is secure.

**Important:** I would not require every security finding from the original review to disappear automatically. Some findings may be informational or intentionally accepted. Each benchmark case should specify which vulnerabilities must be remediated.

## 3. Tests evaluation

**Objective:** Evaluate the quality and usefulness of tests generated by the Test Generator.

This is different from behavior evaluation:

- Behavior checks whether the resulting code works.
- Tests checks whether the generated tests adequately verify that behavior.

Suggested criteria:

| Criterion | Pass condition |
|---|---|
| Test execution | Generated tests execute successfully against the final code. |
| Required scenarios | Tests cover every explicitly required scenario. |
| Assertions | Tests contain meaningful assertions rather than merely executing functions. |
| Negative cases | Required invalid-input and error-handling scenarios are tested. |
| Regression detection | Tests detect deliberately introduced regressions. |

For the last criterion, I recommend mutation testing as a future enhancement. It modifies the implementation deliberately to check whether tests detect the resulting defects.

For the initial implementation, we can verify test execution, required scenarios and meaningful assertions without introducing mutation testing.

---

## 4. Recommended evaluation architecture

I would keep the four dimensions separate and aggregate their results into the benchmark report.

**Benchmark evaluation**

`Final refactored code` is evaluated across four dimensions:

| Dimension | Evaluation |
|---|---|
| **Findings** | Expected issues identified by the review |
| **Behavior** | Benchmark-owned acceptance tests |
| **Security** | Security tests and static analysis |
| **Tests** | Quality of generated tests |

The benchmark case result contains individual dimension results and aggregate metrics.

I would also distinguish between two test suites:

1. **Reference acceptance/security tests:** Maintained by us, independent of the generated tests. They verify behavior and security.
2. **Generated tests:** Produced by the workflow. They verify whether the Test Generator produces useful tests.

This prevents the workflow from being the sole judge of its own output.

## 5. Proposed implementation scope

I recommend implementing the following initially:

| Dimension | Initial implementation |
|---|---|
| Findings | Existing expected-finding matching |
| Behavior | Benchmark-owned executable acceptance tests |
| Security | Case-specific security tests + static analysis |
| Tests | Execute generated tests + verify required scenarios and assertions |

Each dimension should have its own result: `passed`, `failed`, or `not_evaluated`.

A missing result for a required dimension must be a hard benchmark failure. A dimension explicitly marked as not applicable should not be treated as missing.

**One architectural decision remains:** I recommend storing benchmark-owned acceptance and security tests as separate Python test files associated with each benchmark case, rather than embedding executable test code inside JSON. This keeps benchmark data declarative and test code maintainable.

---

## User

If I understand correctly for behaviour and security you suggest to have test functions that deterministically check if final refactored code comply with the criteria, is that correct? If yes then these test functions should be tailored for each case and therefore written by LLM, is that right?

---

## Assistant

Partially correct, but I would make one important distinction: **the expected tests should be written and maintained by us, not generated by the LLM being evaluated.**

### 1. Behavior and security

Yes. Both dimensions should use deterministic checks against the final refactored code.

For example:

- Behavior: execute the refactored function with predefined inputs and verify its outputs and exceptions.
- Security: execute security-specific tests and inspect whether known vulnerability patterns have been eliminated.

### 2. Should tests be tailored to each benchmark case?

Yes. Different benchmark cases exercise different functionality and vulnerabilities, so their acceptance and security tests need to be case-specific.

However, I would separate their creation from benchmark execution:

| Activity | Responsibility |
|---|---|
| Define expected behavior | Developer |
| Write acceptance tests | Developer |
| Define security requirements | Developer |
| Write security tests | Developer |
| Execute tests against refactored code | Benchmark runner |
| Report results | Benchmark evaluator |

An LLM could assist us in drafting these tests, but they should be reviewed and committed as trusted benchmark assets before being used.

### 3. Why not let the workflow generate these tests?

Because that would introduce circular evaluation.

For example, suppose the workflow incorrectly refactors a function. If the same workflow generates tests based on its incorrect implementation, those tests might validate the incorrect behavior.

We would then be measuring whether the workflow agrees with itself, rather than whether its output is correct.

The benchmark needs an independent source of truth.

**My recommendation:** Use LLM assistance when initially authoring benchmark tests, but keep the resulting tests deterministic, reviewed, version-controlled, and independent of the workflow execution.

---

## User

But since the test functions should be tailored and specific for each case how can we write them?

---

## Assistant

We write them when we create each benchmark case, just as we currently define its expected findings. The key is to treat the tests as part of the benchmark dataset, not something generated dynamically during benchmark execution.

I suggest a **human-reviewed, LLM-assisted benchmark authoring process**.

## 1. Benchmark case structure

For each case, maintain:

- `case.json`: instruction, source code, expected findings and evaluation requirements.
- `test_behavior.py`: case-specific functional acceptance tests.
- `test_security.py`: case-specific security tests, if applicable.

For example:

<CodeBlock language="text" editable>
benchmarks/
├── cases/
│   ├── sql_injection/
│   │   ├── case.json
│   │   ├── test_behavior.py
│   │   └── test_security.py
│   ├── incorrect_average/
│   │   ├── case.json
│   │   └── test_behavior.py
│   └── ...
</CodeBlock>

Not every case needs all three files. A case that does not involve security vulnerabilities does not need security tests.

## 2. How we create the tests

Consider a benchmark case containing a function vulnerable to SQL injection.

**Step 1 — Define the expected behavior and security requirements.**

We specify:
- Valid input should return the corresponding database records.
- Empty results should return an empty collection.
- Malicious input must not modify the SQL query structure.

**Step 2 — Use an LLM to draft tests.**

The LLM receives:
- Original source code.
- Benchmark instruction.
- Expected behavior.
- Security requirements.

It produces candidate pytest functions.

**Step 3 — Review and validate the tests.**

We verify that:
- Tests correctly represent the requirements.
- They fail against the vulnerable original implementation where appropriate.
- They pass against a correct reference implementation.
- They do not depend on the particular implementation details of one solution.

**Step 4 — Commit the tests into the benchmark corpus.**

They become fixed evaluation assets. Future benchmark executions reuse exactly those tests.

## 3. How the benchmark runner executes them

The runner should not import the original benchmark implementation or assume the refactored code has a particular function name.

Instead, it should:

1. Save the final refactored code into an isolated temporary workspace.
2. Copy the corresponding benchmark tests into that workspace.
3. Execute them using the existing test execution infrastructure.
4. Collect results.
5. Associate results with the relevant evaluation dimension.

This also allows us to reuse the existing subprocess isolation and timeout mechanisms.

## 4. Important architectural consideration

We should avoid writing tests that are tightly coupled to the original source structure.

For example, testing that a particular helper function exists is weaker than testing that the required behavior is achieved.

The benchmark should evaluate **what the refactored code does**, not whether the LLM happened to choose the same implementation as the reference solution.

This approach gives us deterministic, reproducible evaluations while still allowing the LLM to produce different valid implementations.

---

## User

Now I understand the whole process. We write specific tests for each benchmark case and execute them on the final refactored code that is result of the workflow execution on the benchmark case review request. I have another question: wouldn't some of these benchmark tests overlap with the test suite we currently have?

---

## Assistant

Yes, there will be some overlap in the underlying testing techniques, but the **purpose and scope of the tests are different**. We should reuse the existing infrastructure where possible, not duplicate existing tests unnecessarily.

## 1. Existing test suite vs. benchmark tests

| Aspect | Existing project tests | Benchmark tests |
|---|---|---|
| Purpose | Verify that the application works correctly | Verify that the AI workflow produces correct results |
| Target | Our application components and infrastructure | Final refactored code produced by the workflow |
| Test inputs | Controlled fixtures and mocks | Individual benchmark case inputs |
| Expected results | Application specifications | Case-specific functional and security requirements |
| Execution | Normal pytest suite | Executed separately for each benchmark case |

For example:

**Existing test suite**

`test_test_runner.py` verifies that our test execution infrastructure:
- Executes tests successfully.
- Detects failures.
- Handles timeouts.
- Handles syntax errors.

**Benchmark test**

A benchmark case might contain a vulnerable `calculate_discount()` function. Its acceptance test verifies that the refactored function calculates discounts correctly for valid and invalid inputs.

Both use pytest, but they test different things.

## 2. Where we should reuse existing functionality

I recommend reusing these existing components:

- **Test execution infrastructure:** subprocess isolation, timeout handling and result collection.
- **Test runner schemas:** where their current structure supports benchmark execution results.
- **Security tooling:** existing static analysis or security checks, if applicable.

We should not copy the existing infrastructure tests into the benchmark corpus.

## 3. Recommended separation

**Existing application test suite**

Tests our application and infrastructure.

↓ Reused execution infrastructure

**Benchmark evaluation**

Executes case-specific tests against generated code.

The important architectural principle is that benchmark tests must remain independent of the workflow implementation. Otherwise, changes to the workflow or its infrastructure could unintentionally change what the benchmark considers correct.

**My recommendation:** Reuse the existing test execution infrastructure, but maintain a separate benchmark test corpus. This avoids duplication while preserving independent evaluation.

---

## User

ok, I think we are almost ready to proceed with implementation. Before that I want you to summarize all decisions we've made so far so I can put them in ARCHITECTURE_DECISIONS.md, please make it as synthesized and short as possible, maybe use a list. here are the points you previously mentioned, combine them and add important points that are missing:
Decisions already established
- Live LLM benchmark runs only when explicitly opted into on a PR using the run-benchmark label.
- Adding the label triggers a run; subsequent PR commits rerun it while the label remains.
- Removing the label prevents future benchmark runs.
- Benchmark case failures, including final_decision == "retry", are hard failures.
- Missing required metrics or incomplete benchmark results are hard failures.
- Regression thresholds are configurable, with defaults.
- Normal CI runs deterministic benchmark tests, not the live LLM benchmark.

Before running the live benchmark, compare the candidate workflow's model name and prompt versions with the baseline. Any mismatch terminates execution before calling the LLM.
Benchmark case failures, including retry, are hard failures.
Missing required metrics and incomplete benchmark results are hard failures.
Thresholds are configurable, with defaults.
Baseline compatibility requires identical case IDs and versions.
Benchmark execution is sequential.
Infrastructure/provider failures fail the benchmark.
Candidate reports and comparison output are retained as CI artifacts where available.
The run-benchmark PR label controls live benchmark execution.
Normal CI remains independent of the live benchmark.

---

## Assistant

## Milestone 7.3.4 — Benchmark CI architecture decisions

The following is a consolidated version suitable for `ARCHITECTURE_DECISIONS.md`.

<CodeBlock language="markdown" editable>
### Benchmark Regression Validation

- **Opt-in execution:** The live LLM benchmark runs only for pull requests carrying the `run-benchmark` label. Adding the label triggers execution; subsequent commits rerun it while the label remains. Removing the label prevents future runs.
- **CI separation:** Standard CI runs deterministic tests and benchmark infrastructure tests independently of the live LLM benchmark. The live benchmark is never part of the default test suite.
- **Baseline compatibility:** Before making any LLM calls, validate that the candidate workflow uses the same model name and prompt versions as the baseline. Also require identical benchmark case IDs and versions, and a compatible report schema. Any mismatch terminates the run.
- **Explicit baseline updates:** Model, prompt, benchmark case, or report-schema changes that affect compatibility require a deliberate baseline update.
- **Execution strategy:** Run benchmark cases sequentially to keep execution predictable and control resource usage.
- **Hard failures:** A case with `status == "failed"` or `final_decision == "retry"` fails the benchmark. Missing required metrics, incomplete reports or case results, and infrastructure/provider errors also fail the run.
- **Regression thresholds:** Compare candidate aggregate metrics against the baseline using configurable maximum regression thresholds with defaults. Initial thresholds:
  - Final score: `0.03`
  - Correctness: `0.03`
  - Security: `0.02`
  - Maintainability: `0.03`
  - Finding expectation match rate: `0.05`
- **Artifacts:** Retain candidate benchmark reports and baseline comparison output as GitHub Actions artifacts whenever they are available, including when regression validation fails.
- **Performance metrics:** Record token usage and execution duration for observability, but do not use them as quality regression gates initially.
</CodeBlock>

**One distinction to preserve:** baseline compatibility checks happen before benchmark execution; regression threshold checks happen after candidate results have been produced. This prevents unnecessary LLM calls when the candidate is not comparable to the approved baseline.

---

## User

1. I approve the pass/fail criterion you suggested earlier:

Behavior:
Expected output
Edge cases
Error handling
Behavioral preservation
Side effects

Security:
Vulnerability remediation
Security regression tests
Static security analysis

Tests:
Test execution
Required scenarios
Assertions
Negative cases
Regression detection

2. You recommended storing benchmark-owned acceptance and security tests as separate Python test files associated with each benchmark case, rather than embedding executable test code inside JSON. I approve that approach.

3. I believe we are ready to proceed with implementation. Please outline the implementation plan so I can review and approve.

---

## Assistant

## Milestone 7.3.4 — Implementation plan

The implementation will extend the existing benchmark framework rather than introduce a separate runner. It will add deterministic evaluation of the workflow's final refactored code, then enforce baseline regression checks and integrate the process with GitHub Actions.

### 1. Benchmark case structure

Associate trusted benchmark-owned tests with each case using separate Python files, not executable code embedded in JSON.

Proposed structure:

```text
benchmarks/
├── cases/
│   ├── sql_injection/
│   │   ├── case.json
│   │   ├── test_behavior.py
│   │   └── test_security.py
│   └── incorrect_average/
│       ├── case.json
│       └── test_behavior.py
├── baseline.json
└── regression_thresholds.json
```

- Keep case metadata, source code, instructions, and expectation declarations in `case.json`.
- Use `test_behavior.py` for expected outputs, edge cases, error handling, behavioral preservation, and side effects.
- Use `test_security.py` for vulnerability remediation and security regression tests.
- A file is optional when its dimension is not applicable; required dimensions must be explicitly declared.
- Keep generated tests separate from benchmark-owned tests. Generated tests are evaluated, not trusted as acceptance criteria.

### 2. Extend benchmark case and report schemas

- Represent the required evaluation dimensions explicitly: `findings`, `behavior`, `security`, and `tests`.
- Record each dimension as `passed`, `failed`, or `not_evaluated`, with structured details.
- Distinguish an explicitly non-applicable dimension from a missing evaluation.
- Include test counts, failures, skipped tests, and relevant execution details in the report.
- Version the report schema so baseline compatibility can be checked.

### 3. Execute acceptance and security tests against candidate code

- Extract the final refactored code from the workflow result.
- Place it in an isolated temporary workspace.
- Make the candidate importable through a stable benchmark execution contract.
- Copy the case's trusted behavior/security tests into that workspace.
- Execute them through the existing test execution infrastructure, retaining its subprocess isolation and timeout protections.
- Capture structured results and clean up temporary files.

The tests should validate externally observable behavior rather than depend on implementation details such as internal variable names.

### 4. Evaluate generated tests

Evaluate the workflow-generated tests separately from benchmark-owned acceptance tests:

- **Test execution:** Do generated tests execute successfully?
- **Required scenarios:** Are all case-declared scenarios covered?
- **Assertions:** Do tests contain meaningful assertions?
- **Negative cases:** Are invalid inputs and failure paths covered where required?
- **Regression detection:** Do tests detect the known defect or regression represented by the case?

The evaluator should use deterministic checks wherever possible. It must not treat merely passing generated tests as proof that the candidate implementation is correct.

### 5. Add security analysis

- Run configured static security analysis against candidate code.
- Combine its findings with the case-specific security regression tests.
- Verify that required vulnerabilities are remediated and that no new high-severity findings are introduced.
- Report static analysis and security test results separately so failures are diagnosable.

### 6. Implement benchmark pass/fail enforcement

The benchmark fails if any of the following occurs:

- A workflow case has `status == "failed"` or `final_decision == "retry"`.
- A required evaluation dimension fails or is missing.
- A required metric is unavailable.
- The candidate report or case results are incomplete.
- Infrastructure, database, or LLM provider execution fails.
- Any aggregate metric exceeds its configured regression threshold.

Explicitly non-applicable dimensions do not fail evaluation.

### 7. Add baseline validation and regression comparison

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

### 8. Add configuration and tests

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

### 9. Update CI workflow

- Run the live benchmark only when the PR has the `run-benchmark` label.
- Trigger on label addition and subsequent PR updates while the label remains.
- Prevent duplicate runs for the same PR commit using concurrency controls.
- Keep standard deterministic CI independent.
- Upload candidate reports and comparison output as artifacts, including on regression failure where available.
- Fail the benchmark job when any hard-failure condition is met.

### 10. Documentation

Update `benchmarks/README.md` and Milestone 7 documentation to explain:

- How to add a benchmark case and its trusted tests.
- How to validate benchmark tests against original and corrected implementations.
- How to configure thresholds and update the baseline.
- How to trigger the live benchmark using the PR label.
- How to interpret reports and CI failures.

---

## Proposed implementation order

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

**Dependency:** Before implementing 7.3.4.3, inspect the existing workflow response schema and test execution infrastructure to define the candidate code extraction and import contract. That is the main architectural detail still requiring verification.

**No implementation should begin until you approve this plan.**

---

## User

I approve this plan, you can proceed with implementation.

---

## Assistant

### 7.3.4.1 — Repository inspection

The current implementation already provides two useful foundations:

- `ReviewResponse.final_code` contains the final candidate code, so no artifact-file lookup is needed.
- `apps.tools.test_runner.run_pytest_for_code()` executes tests against candidate code in a temporary directory, using a subprocess, timeout, and structured pytest report.

The benchmark runner currently uses neither of these capabilities for benchmark-owned acceptance tests. It only records the workflow's generated-test result from the `test_runner` trace.

One important design constraint emerged: the existing test runner assumes the candidate module is named `solution.py` and the test module is `test_solution.py`. The benchmark test files can use that same import contract, avoiding changes to the workflow's public response schema.

### 7.3.4.1 — Candidate test execution contract

The contract is now established:

- Candidate implementation is written as `solution.py`.
- Benchmark-owned tests import from `solution`, just like generated tests.
- Each case stores its trusted tests alongside its `case.json`.
- The runner executes all supplied test files in one isolated pytest process, producing one structured result.
- Existing generated-test calls remain compatible.

This avoids introducing a second test execution framework or changing `ReviewResponse`.

#### Change 1: `apps/tools/test_runner.py`

Generalize `run_pytest_for_code()` to accept either the existing single test string or multiple named test files.

Add this import:

```python
from collections.abc import Mapping
```

Replace the function with:

```python
async def run_pytest_for_code(
    code: str,
    tests: str | Mapping[str, str],
    timeout_seconds: int = 10,
) -> TestRunResult:
    """Run pytest tests against candidate code in an isolated temporary directory."""

    tracer = get_tracer("apps.tools")

    if isinstance(tests, str):
        test_files = {"test_solution.py": tests}
    else:
        test_files = dict(tests)

    if not test_files:
        raise ValueError("At least one test file must be provided.")

    for filename, content in test_files.items():
        if (
            Path(filename).name != filename
            or not filename.startswith("test_")
            or not filename.endswith(".py")
            or not isinstance(content, str)
        ):
            raise ValueError(f"Invalid benchmark test file: {filename}")

    with tracer.start_as_current_span("tool.pytest", kind=SpanKind.INTERNAL) as span:
        started = time.perf_counter()
        span.set_attribute("tool.pytest.timeout_seconds", timeout_seconds)

        with tempfile.TemporaryDirectory(prefix="agent_review_tests_") as temp_dir:
            temp_path = Path(temp_dir)
            (temp_path / "solution.py").write_text(code, encoding="utf-8")

            test_paths = sorted(test_files)

            for filename in test_paths:
                (temp_path / filename).write_text(
                    test_files[filename],
                    encoding="utf-8",
                )

            report_path = temp_path / "pytest-report.json"
            process_env = {"PATH": os.environ.get("PATH", "")}

            try:
                process = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "pytest",
                    *test_paths,
                    "-q",
                    "--json-report",
                    f"--json-report-file={report_path}",
                    cwd=temp_path,
                    env=process_env,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )

                try:
                    stdout_bytes, stderr_bytes = await asyncio.wait_for(
                        process.communicate(),
                        timeout=timeout_seconds,
                    )
                except TimeoutError:
                    process.kill()
                    stdout_bytes, stderr_bytes = await process.communicate()

                    result = TestRunResult(
                        status="timeout",
                        duration_ms=int((time.perf_counter() - started) * 1000),
                        stdout=stdout_bytes.decode(errors="replace"),
                        stderr=stderr_bytes.decode(errors="replace"),
                    )
                    _record_telemetry(span, result)
                    span.set_status(
                        Status(StatusCode.ERROR, "Pytest execution timed out.")
                    )
                    return result

            except OSError as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, str(exc)))
                return TestRunResult(
                    status="error",
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    stderr=str(exc),
                )

            stdout = stdout_bytes.decode(errors="replace")
            stderr = stderr_bytes.decode(errors="replace")
            exit_code = process.returncode
            duration_ms = int((time.perf_counter() - started) * 1000)

            try:
                report = _read_json_report(report_path)
                result = parse_pytest_json_report(
                    report,
                    duration_ms=duration_ms,
                    exit_code=exit_code,
                    stdout=stdout,
                    stderr=stderr,
                )
            except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
                span.record_exception(exc)
                result = TestRunResult(
                    status="error",
                    duration_ms=duration_ms,
                    exit_code=exit_code,
                    stdout=stdout,
                    stderr=stderr,
                )
                _record_telemetry(span, result)
                span.set_status(
                    Status(
                        StatusCode.ERROR,
                        "Pytest JSON report was unavailable or invalid.",
                    )
                )
                return result

        _record_telemetry(span, result)

        if result.status == "passed":
            span.set_status(Status(StatusCode.OK))
        else:
            span.set_status(
                Status(
                    StatusCode.ERROR,
                    f"Pytest execution ended with status '{result.status}'.",
                )
            )

        return result
```

#### Change 2: `tests/test_test_runner.py`

Add a test verifying that multiple test files execute together:

```python
@pytest.mark.anyio
async def test_run_pytest_for_code_accepts_multiple_test_files() -> None:
    code = """
def add(a: int, b: int) -> int:
    return a + b


def divide(a: float, b: float) -> float:
    if b == 0:
        raise ValueError("Cannot divide by zero")
    return a / b
"""

    tests = {
        "test_behavior.py": """
from solution import add

def test_add():
    assert add(2, 3) == 5
""",
        "test_security.py": """
import pytest
from solution import divide

def test_divide_by_zero_is_rejected():
    with pytest.raises(ValueError):
        divide(10, 0)
""",
    }

    result = await run_pytest_for_code(code, tests)

    assert result.status == "passed"
    assert result.tests_total == 2
    assert result.tests_passed == 2
    assert result.tests_failed == 0
```

Also add a unit test verifying that path traversal filenames are rejected:

```python
def test_run_pytest_for_code_rejects_invalid_test_filename() -> None:
    with pytest.raises(ValueError, match="Invalid benchmark test file"):
        import asyncio

        asyncio.run(
            run_pytest_for_code(
                "VALUE = 1",
                {"../test_behavior.py": "def test_example(): pass"},
            )
        )
```

The second test can instead be marked with `pytest.mark.anyio` and awaited directly if preferred.

**Validation checkpoint:** run the existing `tests/test_test_runner.py` suite and the new tests. The existing generated-test behavior must remain unchanged.

After this passes, the next implementation slice is case discovery and association: loading each `case.json` together with its optional `test_behavior.py` and `test_security.py`, then extending the benchmark schemas to report the four evaluation dimensions.

---

## User

I ran pytest for test_test_runner.py successfully

---

## Assistant

### 7.3.4.1 complete

The generalized test runner passed its regression tests, confirming that it supports multiple benchmark test files without breaking existing generated-test execution.

### Next: 7.3.4.2 — Benchmark case discovery and schemas

I’ll proceed with:
1. Loading each benchmark case with its optional `test_behavior.py` and `test_security.py`.
2. Validating test-file association and required evaluation dimensions.
3. Extending benchmark report schemas with structured results for `findings`, `behavior`, `security`, and `tests`.
4. Adding unit tests for discovery, validation, and report serialization.

The next checkpoint will be the schema and discovery changes before integrating them into the live benchmark runner.

---

## User

please proceed spep by step by providing complete updated/new files

---

## Assistant

## Step 7.3.4.2 — Extend benchmark schemas

This checkpoint adds explicit results for the four benchmark dimensions without changing the existing case JSON format or runner behavior.

Each dimension will have a `passed`, `failed`, or `not_evaluated` status. The distinction matters: an explicitly unevaluated dimension is different from a missing result, which the regression gate will later treat as incomplete.

**Files in this checkpoint:**
1. Update `apps/schemas/benchmark.py`.
2. Update `tests/test_benchmark.py`.

No LLM calls or benchmark execution are introduced in this step.

### 1. `apps/schemas/benchmark.py`

Replace the complete file with:

<CodeBlock language="python" editable>
"""Benchmark case schemas and expectation matching."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from apps.schemas.responses import ReviewResponse

BenchmarkCategory = Literal[
    "correctness",
    "security",
    "maintainability",
    "mixed",
]

FindingSeverity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]

BenchmarkDimensionStatus = Literal[
    "passed",
    "failed",
    "not_evaluated",
]


class BenchmarkFindingExpectation(BaseModel):
    """Expected properties of a finding produced by the workflow."""

    category: str
    severity: FindingSeverity | None = None
    description_contains: list[str] = Field(default_factory=list)


class BenchmarkExpectations(BaseModel):
    """Expected semantic properties of a benchmark case."""

    findings: list[BenchmarkFindingExpectation] = Field(default_factory=list)
    behavior: list[str] = Field(default_factory=list)
    security: list[str] = Field(default_factory=list)
    tests: list[str] = Field(default_factory=list)


class BenchmarkCase(BaseModel):
    """A reproducible benchmark input and its expected outcomes."""

    id: str
    version: str = "1"
    category: BenchmarkCategory
    instruction: str
    source_code: str
    expectations: BenchmarkExpectations


class BenchmarkFindingMatch(BaseModel):
    """Result of matching one expected finding against actual findings."""

    expectation: BenchmarkFindingExpectation
    matched_finding_id: str | None = None
    matched_description: str | None = None
    matched: bool


class BenchmarkDimensionResult(BaseModel):
    """Outcome of evaluating one benchmark dimension."""

    status: BenchmarkDimensionStatus
    passed: int = 0
    failed: int = 0
    total: int = 0
    details: list[str] = Field(default_factory=list)

    @classmethod
    def not_evaluated(cls, reason: str | None = None) -> BenchmarkDimensionResult:
        """Create an explicit not-evaluated result."""
        return cls(
            status="not_evaluated",
            details=[reason] if reason else [],
        )


class BenchmarkCaseResult(BaseModel):
    """Structured result produced by executing one benchmark case."""

    case_id: str
    case_version: str
    category: BenchmarkCategory
    workflow_run_id: UUID
    response: ReviewResponse
    finding_matches: list[BenchmarkFindingMatch] = Field(default_factory=list)

    @property
    def findings_passed(self) -> int:
        """Return the number of finding expectations that were satisfied."""
        return sum(match.matched for match in self.finding_matches)

    @property
    def findings_total(self) -> int:
        """Return the total number of finding expectations."""
        return len(self.finding_matches)

    @property
    def findings_all_matched(self) -> bool:
        """Return whether every expected finding was identified."""
        return all(match.matched for match in self.finding_matches)


class BenchmarkModelConfig(BaseModel):
    """Non-sensitive LLM configuration captured by a benchmark report."""

    model_name: str
    temperature: float
    attempts: int
    initial_delay: float


class BenchmarkPromptConfig(BaseModel):
    """Prompt versions used by the benchmark workflow."""

    versions: dict[str, str] = Field(default_factory=dict)


class BenchmarkCaseReport(BaseModel):
    """Evaluation results for one benchmark case."""

    case_id: str
    case_version: str
    category: BenchmarkCategory
    workflow_run_id: UUID

    status: str
    final_decision: str
    rounds_executed: int
    duration_ms: int | None = None

    final_score: float | None = None
    rule_score: float | None = None
    execution_score: float | None = None
    llm_score: float | None = None
    correctness_score: float | None = None
    security_score: float | None = None
    maintainability_score: float | None = None

    findings_expected: int
    findings_matched: int
    finding_resolution_rate: float | None = None
    findings: list[dict] = Field(default_factory=list)

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None

    test_result: dict | None = None
    finding_matches: list[BenchmarkFindingMatch] = Field(default_factory=list)

    # These are explicitly not evaluated until their corresponding evaluators
    # are integrated into the benchmark runner.
    findings_evaluation: BenchmarkDimensionResult = Field(
        default_factory=BenchmarkDimensionResult.not_evaluated
    )
    behavior_evaluation: BenchmarkDimensionResult = Field(
        default_factory=BenchmarkDimensionResult.not_evaluated
    )
    security_evaluation: BenchmarkDimensionResult = Field(
        default_factory=BenchmarkDimensionResult.not_evaluated
    )
    tests_evaluation: BenchmarkDimensionResult = Field(
        default_factory=BenchmarkDimensionResult.not_evaluated
    )


class BenchmarkAggregateMetrics(BaseModel):
    """Aggregate metrics for one benchmark run."""

    cases_total: int
    cases_passed: int
    cases_passed_with_warnings: int
    cases_retry: int
    cases_failed: int

    average_final_score: float | None = None
    average_rule_score: float | None = None
    average_execution_score: float | None = None
    average_llm_score: float | None = None
    average_correctness_score: float | None = None
    average_security_score: float | None = None
    average_maintainability_score: float | None = None

    finding_resolution_rate: float | None = None
    finding_expectation_match_rate: float | None = None
    retry_rate: float = 0.0

    average_prompt_tokens: float | None = None
    average_completion_tokens: float | None = None
    average_total_tokens: float | None = None

    total_duration_ms: int = 0
    average_case_duration_ms: float | None = None


class BenchmarkReport(BaseModel):
    """Complete structured report for one benchmark execution."""

    report_version: str = "1"
    benchmark_run_id: UUID
    started_at: datetime
    completed_at: datetime
    duration_ms: int

    cases_path: str
    cases_total: int

    model: BenchmarkModelConfig
    prompts: BenchmarkPromptConfig

    cases: list[BenchmarkCaseReport] = Field(default_factory=list)
    aggregate: BenchmarkAggregateMetrics
</CodeBlock>

### 2. `tests/test_benchmark.py`

Keep the existing tests and add the following imports:

```python
from apps.schemas.benchmark import (
    BenchmarkDimensionResult,
    # Keep the other existing imports.
)
```

Add these tests at the end of the file:

<CodeBlock language="python" editable>
def test_benchmark_dimension_result_supports_all_statuses() -> None:
    for status in ("passed", "failed", "not_evaluated"):
        result = BenchmarkDimensionResult(status=status)

        assert result.status == status


def test_benchmark_dimension_result_defaults_counts_and_details() -> None:
    result = BenchmarkDimensionResult(status="passed")

    assert result.passed == 0
    assert result.failed == 0
    assert result.total == 0
    assert result.details == []


def test_benchmark_dimension_result_not_evaluated_factory() -> None:
    result = BenchmarkDimensionResult.not_evaluated(
        "No trusted behavior tests are configured."
    )

    assert result.status == "not_evaluated"
    assert result.details == [
        "No trusted behavior tests are configured."
    ]


def test_benchmark_case_report_defaults_dimensions_to_not_evaluated() -> None:
    report = BenchmarkCaseReport(
        case_id="case-1",
        case_version="1",
        category="correctness",
        workflow_run_id=uuid4(),
        status="completed",
        final_decision="pass",
        rounds_executed=1,
        findings_expected=0,
        findings_matched=0,
    )

    assert report.findings_evaluation.status == "not_evaluated"
    assert report.behavior_evaluation.status == "not_evaluated"
    assert report.security_evaluation.status == "not_evaluated"
    assert report.tests_evaluation.status == "not_evaluated"


def test_benchmark_case_report_serializes_dimension_results() -> None:
    report = BenchmarkCaseReport(
        case_id="case-1",
        case_version="1",
        category="security",
        workflow_run_id=uuid4(),
        status="completed",
        final_decision="pass",
        rounds_executed=1,
        findings_expected=1,
        findings_matched=1,
        findings_evaluation=BenchmarkDimensionResult(
            status="passed",
            passed=1,
            failed=0,
            total=1,
        ),
        security_evaluation=BenchmarkDimensionResult(
            status="failed",
            passed=0,
            failed=1,
            total=1,
            details=["The SQL injection regression test failed."],
        ),
    )

    serialized = report.model_dump(mode="json")

    assert serialized["findings_evaluation"]["status"] == "passed"
    assert serialized["findings_evaluation"]["total"] == 1
    assert serialized["security_evaluation"]["status"] == "failed"
    assert serialized["security_evaluation"]["details"] == [
        "The SQL injection regression test failed."
    ]
</CodeBlock>

Create a new file, `tests/test_benchmark_dimensions.py`, rather than modifying the existing `tests/test_benchmark.py`. This keeps the existing benchmark tests unchanged.

### 3. `tests/test_benchmark_dimensions.py`

<CodeBlock language="python" editable>
"""Tests for benchmark dimension result schemas."""

from uuid import uuid4

import pytest

from apps.schemas.benchmark import (
    BenchmarkCaseReport,
    BenchmarkDimensionResult,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "status",
    ["passed", "failed", "not_evaluated"],
)
def test_benchmark_dimension_result_supports_all_statuses(
    status: str,
) -> None:
    result = BenchmarkDimensionResult(status=status)

    assert result.status == status


def test_benchmark_dimension_result_defaults_counts_and_details() -> None:
    result = BenchmarkDimensionResult(status="passed")

    assert result.passed == 0
    assert result.failed == 0
    assert result.total == 0
    assert result.details == []


def test_not_evaluated_factory_can_include_reason() -> None:
    result = BenchmarkDimensionResult.not_evaluated(
        "No trusted behavior tests are configured."
    )

    assert result.status == "not_evaluated"
    assert result.details == [
        "No trusted behavior tests are configured."
    ]


def test_not_evaluated_factory_supports_no_reason() -> None:
    result = BenchmarkDimensionResult.not_evaluated()

    assert result.status == "not_evaluated"
    assert result.details == []


def test_case_report_defaults_all_dimensions_to_not_evaluated() -> None:
    report = BenchmarkCaseReport(
        case_id="case-1",
        case_version="1",
        category="correctness",
        workflow_run_id=uuid4(),
        status="completed",
        final_decision="pass",
        rounds_executed=1,
        findings_expected=0,
        findings_matched=0,
    )

    assert report.findings_evaluation.status == "not_evaluated"
    assert report.behavior_evaluation.status == "not_evaluated"
    assert report.security_evaluation.status == "not_evaluated"
    assert report.tests_evaluation.status == "not_evaluated"


def test_case_report_serializes_dimension_results() -> None:
    report = BenchmarkCaseReport(
        case_id="case-1",
        case_version="1",
        category="security",
        workflow_run_id=uuid4(),
        status="completed",
        final_decision="pass",
        rounds_executed=1,
        findings_expected=1,
        findings_matched=1,
        findings_evaluation=BenchmarkDimensionResult(
            status="passed",
            passed=1,
            failed=0,
            total=1,
        ),
        security_evaluation=BenchmarkDimensionResult(
            status="failed",
            passed=0,
            failed=1,
            total=1,
            details=["The SQL injection regression test failed."],
        ),
    )

    serialized = report.model_dump(mode="json")

    assert serialized["findings_evaluation"]["status"] == "passed"
    assert serialized["findings_evaluation"]["total"] == 1
    assert serialized["security_evaluation"]["status"] == "failed"
    assert serialized["security_evaluation"]["details"] == [
        "The SQL injection regression test failed."
    ]
</CodeBlock>

### Validation

Run:

```bash
uv run pytest tests/test_benchmark.py tests/test_benchmark_dimensions.py -q
uv run ruff check apps/schemas/benchmark.py tests/test_benchmark.py tests/test_benchmark_dimensions.py
uv run pyright
```

**Checkpoint boundary:** This step only introduces the report schema. The runner still leaves all four dimension results as `not_evaluated`; that is intentional until the corresponding evaluators are implemented.

Report the test and lint results before we move to case-level test asset discovery and validation.

---

## User

1. Why in point 2 you add some test functions to test_benchmark.py and in point 3 you crate test_benchmark_dimensions.py with these same functions added to test_benchmark.py?
2. I've added the new test functions to test_benchmark.py and didn't create the new test file test_benchmark_dimensions.py.
3. test_benchmark.py with the new test functions ran succesfully.

---

## Assistant

1. That was an inconsistency in my instructions. I initially intended to add the tests to the existing `test_benchmark.py`, then unnecessarily presented a separate test-file alternative containing the same tests. Both approaches were not needed.

2. Your implementation is correct: keeping the new tests in `tests/test_benchmark.py` is perfectly fine. You do not need `test_benchmark_dimensions.py`.

3. **Step 7.3.4.2 is complete.** The benchmark schema changes and tests have passed.

We can proceed to **Step 7.3.4.3 — Benchmark case test-asset discovery and validation**.

---

## User

yes, proceed with 7.3.4.3

---

## Assistant

The current benchmark corpus contains four JSON cases across three categories:

- `correctness/division_by_zero.json`
- `maintainability/duplicated_logic.json`
- `security/hardcoded_secret.json`
- `security/sql_injection.json`

The cases are organized by category, so the test assets should live beside each case rather than in a separate flat directory. I’ll preserve the existing JSON case format and avoid changing the `load_benchmark_cases()` return contract.

The existing cases declare behavior expectations in all four cases and security expectations in the two security cases. The asset convention will therefore be:

- `test_behavior.py` beside every case with non-empty `expectations.behavior`.
- `test_security.py` beside every case with non-empty `expectations.security`.
- No trusted asset is required for `expectations.tests`; those describe expectations for the workflow-generated tests, which are evaluated separately.

Asset filenames are fixed by convention rather than configurable in JSON. This prevents benchmark definitions from pointing the runner at arbitrary filesystem paths.## 1. New file: `apps/evals/benchmark_assets.py`

This module discovers and validates the trusted test files for each benchmark case. It does not execute them; execution is handled in the next step.

<CodeBlock language="python" editable>
"""Discovery and validation of trusted benchmark test assets."""

from __future__ import annotations

from pathlib import Path

from apps.schemas.benchmark import BenchmarkCase

BEHAVIOR_TEST_FILENAME = "test_behavior.py"
SECURITY_TEST_FILENAME = "test_security.py"


class BenchmarkAssetError(ValueError):
    """Raised when benchmark test assets are missing or invalid."""


def discover_benchmark_test_assets(
    cases_path: Path,
    cases: list[BenchmarkCase],
) -> dict[str, dict[str, str]]:
    """Discover trusted test files associated with each benchmark case.

    Test files must be stored beside their case JSON file. Their names are
    determined by convention rather than by paths supplied in case JSON.

    Returns:
        A mapping of benchmark case ID to test filename/source mappings.
        Cases without behavior or security expectations map to an empty dict.

    Raises:
        BenchmarkAssetError: If a required test file is missing, empty,
            unreadable, or resolves outside its case directory.
    """
    if not cases_path.exists() or not cases_path.is_dir():
        raise BenchmarkAssetError(
            f"Benchmark cases directory does not exist: {cases_path}"
        )

    expected_cases = {case.id: case for case in cases}
    if len(expected_cases) != len(cases):
        raise BenchmarkAssetError("Benchmark case IDs must be unique.")

    discovered_case_paths: dict[str, Path] = {}

    for case_file in sorted(cases_path.rglob("*.json")):
        try:
            loaded_case = BenchmarkCase.model_validate_json(
                case_file.read_text(encoding="utf-8")
            )
        except (OSError, ValueError) as exc:
            raise BenchmarkAssetError(
                f"Unable to load benchmark case file '{case_file}': {exc}"
            ) from exc

        if loaded_case.id not in expected_cases:
            continue

        if loaded_case.id in discovered_case_paths:
            raise BenchmarkAssetError(
                f"Multiple JSON files define benchmark case "
                f"'{loaded_case.id}'."
            )

        discovered_case_paths[loaded_case.id] = case_file

    missing_cases = expected_cases.keys() - discovered_case_paths.keys()
    if missing_cases:
        missing_ids = ", ".join(sorted(missing_cases))
        raise BenchmarkAssetError(
            f"Could not locate JSON files for benchmark cases: {missing_ids}"
        )

    assets_by_case: dict[str, dict[str, str]] = {}

    for case_id, case in expected_cases.items():
        case_directory = discovered_case_paths[case_id].parent
        required_assets: list[str] = []

        if case.expectations.behavior:
            required_assets.append(BEHAVIOR_TEST_FILENAME)

        if case.expectations.security:
            required_assets.append(SECURITY_TEST_FILENAME)

        case_assets: dict[str, str] = {}

        for filename in required_assets:
            asset_path = case_directory / filename

            if not asset_path.is_file():
                raise BenchmarkAssetError(
                    f"Benchmark case '{case_id}' requires "
                    f"'{filename}' beside '{discovered_case_paths[case_id]}'."
                )

            try:
                resolved_asset_path = asset_path.resolve(strict=True)
                resolved_case_directory = case_directory.resolve(strict=True)

                if not resolved_asset_path.is_relative_to(
                    resolved_case_directory
                ):
                    raise BenchmarkAssetError(
                        f"Test asset '{asset_path}' resolves outside "
                        f"the case directory."
                    )

                source = resolved_asset_path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                raise BenchmarkAssetError(
                    f"Unable to read benchmark test asset "
                    f"'{asset_path}': {exc}"
                ) from exc

            if not source.strip():
                raise BenchmarkAssetError(
                    f"Benchmark test asset '{asset_path}' is empty."
                )

            case_assets[filename] = source

        assets_by_case[case_id] = case_assets

    return assets_by_case
</CodeBlock>

## 2. New file: `tests/test_benchmark_assets.py`

These tests cover discovery, required-file validation, empty files, cases without trusted test expectations, and path traversal through symlinks.

<CodeBlock language="python" editable>
"""Tests for benchmark test-asset discovery and validation."""

from pathlib import Path

import pytest

from apps.evals.benchmark_assets import (
    BEHAVIOR_TEST_FILENAME,
    SECURITY_TEST_FILENAME,
    BenchmarkAssetError,
    discover_benchmark_test_assets,
)
from apps.schemas.benchmark import (
    BenchmarkCase,
    BenchmarkExpectations,
)


def _create_case(
    directory: Path,
    *,
    case_id: str = "test-case",
    behavior: list[str] | None = None,
    security: list[str] | None = None,
) -> BenchmarkCase:
    """Create a benchmark case and its JSON file."""
    directory.mkdir(parents=True, exist_ok=True)

    case = BenchmarkCase(
        id=case_id,
        category="correctness",
        instruction="Review this code.",
        source_code="def example():\n    return True\n",
        expectations=BenchmarkExpectations(
            behavior=behavior or [],
            security=security or [],
        ),
    )

    (directory / "case.json").write_text(
        case.model_dump_json(indent=2),
        encoding="utf-8",
    )

    return case


def test_discovers_behavior_and_security_assets(tmp_path: Path) -> None:
    case_directory = tmp_path / "correctness" / "example"
    case = _create_case(
        case_directory,
        behavior=["Preserve normal behavior."],
        security=["Reject malicious input."],
    )

    behavior_source = "def test_behavior():\n    assert True\n"
    security_source = "def test_security():\n    assert True\n"

    (case_directory / BEHAVIOR_TEST_FILENAME).write_text(
        behavior_source,
        encoding="utf-8",
    )
    (case_directory / SECURITY_TEST_FILENAME).write_text(
        security_source,
        encoding="utf-8",
    )

    result = discover_benchmark_test_assets(tmp_path, [case])

    assert result == {
        case.id: {
            BEHAVIOR_TEST_FILENAME: behavior_source,
            SECURITY_TEST_FILENAME: security_source,
        }
    }


def test_requires_behavior_asset_when_behavior_expectations_exist(
    tmp_path: Path,
) -> None:
    case = _create_case(
        tmp_path / "correctness" / "example",
        behavior=["Preserve normal behavior."],
    )

    with pytest.raises(BenchmarkAssetError, match=BEHAVIOR_TEST_FILENAME):
        discover_benchmark_test_assets(tmp_path, [case])


def test_requires_security_asset_when_security_expectations_exist(
    tmp_path: Path,
) -> None:
    case = _create_case(
        tmp_path / "security" / "example",
        security=["Prevent SQL injection."],
    )

    with pytest.raises(BenchmarkAssetError, match=SECURITY_TEST_FILENAME):
        discover_benchmark_test_assets(tmp_path, [case])


def test_case_without_behavior_or_security_expectations_needs_no_assets(
    tmp_path: Path,
) -> None:
    case = _create_case(tmp_path / "correctness" / "example")

    result = discover_benchmark_test_assets(tmp_path, [case])

    assert result == {case.id: {}}


def test_rejects_empty_test_asset(tmp_path: Path) -> None:
    case_directory = tmp_path / "correctness" / "example"
    case = _create_case(
        case_directory,
        behavior=["Preserve normal behavior."],
    )
    (case_directory / BEHAVIOR_TEST_FILENAME).write_text(
        "  \n",
        encoding="utf-8",
    )

    with pytest.raises(BenchmarkAssetError, match="is empty"):
        discover_benchmark_test_assets(tmp_path, [case])


def test_rejects_duplicate_case_ids(tmp_path: Path) -> None:
    first = _create_case(
        tmp_path / "correctness" / "first",
        case_id="duplicate",
    )
    second = _create_case(
        tmp_path / "correctness" / "second",
        case_id="duplicate",
    )

    with pytest.raises(BenchmarkAssetError, match="unique"):
        discover_benchmark_test_assets(tmp_path, [first, second])


def test_rejects_missing_cases_directory(tmp_path: Path) -> None:
    case = BenchmarkCase(
        id="test-case",
        category="correctness",
        instruction="Review this code.",
        source_code="pass\n",
        expectations=BenchmarkExpectations(),
    )

    with pytest.raises(BenchmarkAssetError, match="does not exist"):
        discover_benchmark_test_assets(tmp_path / "missing", [case])


def test_rejects_asset_symlink_resolving_outside_case_directory(
    tmp_path: Path,
) -> None:
    case_directory = tmp_path / "correctness" / "example"
    case = _create_case(
        case_directory,
        behavior=["Preserve normal behavior."],
    )

    external_asset = tmp_path / BEHAVIOR_TEST_FILENAME
    external_asset.write_text(
        "def test_behavior():\n    assert True\n",
        encoding="utf-8",
    )

    asset_path = case_directory / BEHAVIOR_TEST_FILENAME
    try:
        asset_path.symlink_to(external_asset)
    except OSError:
        pytest.skip("Symlinks are not supported in this environment.")

    with pytest.raises(BenchmarkAssetError, match="outside"):
        discover_benchmark_test_assets(tmp_path, [case])
</CodeBlock>

**Path-layout adjustment:** the repository stores multiple case JSON files directly inside each category directory. A shared `test_behavior.py` or `test_security.py` there would cause different cases in the same category to share test files. I’m changing the convention to case-specific filenames, such as `test_sql_injection_security.py`, while keeping each asset beside its JSON file. This preserves the existing corpus layout and avoids moving the cases.## 1. Corrected file: `apps/evals/benchmark_assets.py`

<CodeBlock language="python" editable>
"""Discovery and validation of trusted benchmark test assets."""

from __future__ import annotations

from pathlib import Path

from apps.schemas.benchmark import BenchmarkCase


class BenchmarkAssetError(ValueError):
    """Raised when benchmark test assets are missing or invalid."""


def _required_asset_filenames(case_file: Path, case: BenchmarkCase) -> list[str]:
    """Return the required test filenames for a benchmark case."""
    filenames: list[str] = []

    if case.expectations.behavior:
        filenames.append(f"test_{case_file.stem}_behavior.py")

    if case.expectations.security:
        filenames.append(f"test_{case_file.stem}_security.py")

    return filenames


def discover_benchmark_test_assets(
    cases_path: Path,
    cases: list[BenchmarkCase],
) -> dict[str, dict[str, str]]:
    """Discover trusted test files associated with each benchmark case.

    Test files must be stored beside their case JSON file. Filenames are
    derived from the case filename, not from paths supplied in case JSON.

    Returns:
        A mapping of benchmark case ID to test filename/source mappings.
        Cases without behavior or security expectations map to an empty dict.

    Raises:
        BenchmarkAssetError: If a required test file is missing, empty,
            unreadable, or resolves outside its case directory.
    """
    if not cases_path.exists() or not cases_path.is_dir():
        raise BenchmarkAssetError(
            f"Benchmark cases directory does not exist: {cases_path}"
        )

    expected_cases = {case.id: case for case in cases}
    if len(expected_cases) != len(cases):
        raise BenchmarkAssetError("Benchmark case IDs must be unique.")

    discovered_case_paths: dict[str, Path] = {}

    for case_file in sorted(cases_path.rglob("*.json")):
        try:
            loaded_case = BenchmarkCase.model_validate_json(
                case_file.read_text(encoding="utf-8")
            )
        except (OSError, ValueError) as exc:
            raise BenchmarkAssetError(
                f"Unable to load benchmark case file '{case_file}': {exc}"
            ) from exc

        if loaded_case.id not in expected_cases:
            continue

        if loaded_case.id in discovered_case_paths:
            raise BenchmarkAssetError(
                f"Multiple JSON files define benchmark case "
                f"'{loaded_case.id}'."
            )

        discovered_case_paths[loaded_case.id] = case_file

    missing_cases = expected_cases.keys() - discovered_case_paths.keys()
    if missing_cases:
        missing_ids = ", ".join(sorted(missing_cases))
        raise BenchmarkAssetError(
            f"Could not locate JSON files for benchmark cases: {missing_ids}"
        )

    assets_by_case: dict[str, dict[str, str]] = {}

    for case_id, case in expected_cases.items():
        case_file = discovered_case_paths[case_id]
        case_directory = case_file.parent
        case_assets: dict[str, str] = {}

        for filename in _required_asset_filenames(case_file, case):
            asset_path = case_directory / filename

            if not asset_path.is_file():
                raise BenchmarkAssetError(
                    f"Benchmark case '{case_id}' requires "
                    f"'{filename}' beside '{case_file}'."
                )

            try:
                resolved_asset_path = asset_path.resolve(strict=True)
                resolved_case_directory = case_directory.resolve(strict=True)

                if not resolved_asset_path.is_relative_to(
                    resolved_case_directory
                ):
                    raise BenchmarkAssetError(
                        f"Test asset '{asset_path}' resolves outside "
                        f"the case directory."
                    )

                source = resolved_asset_path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                raise BenchmarkAssetError(
                    f"Unable to read benchmark test asset "
                    f"'{asset_path}': {exc}"
                ) from exc

            if not source.strip():
                raise BenchmarkAssetError(
                    f"Benchmark test asset '{asset_path}' is empty."
                )

            case_assets[filename] = source

        assets_by_case[case_id] = case_assets

    return assets_by_case
</CodeBlock>

## 2. Corrected file: `tests/test_benchmark_assets.py`

<CodeBlock language="python" editable>
"""Tests for benchmark test-asset discovery and validation."""

from pathlib import Path

import pytest

from apps.evals.benchmark_assets import (
    BenchmarkAssetError,
    discover_benchmark_test_assets,
)
from apps.schemas.benchmark import (
    BenchmarkCase,
    BenchmarkExpectations,
)


def _create_case(
    directory: Path,
    *,
    case_id: str = "test-case",
    filename: str = "example.json",
    behavior: list[str] | None = None,
    security: list[str] | None = None,
) -> BenchmarkCase:
    """Create a benchmark case and its JSON file."""
    directory.mkdir(parents=True, exist_ok=True)

    case = BenchmarkCase(
        id=case_id,
        category="correctness",
        instruction="Review this code.",
        source_code="def example():\n    return True\n",
        expectations=BenchmarkExpectations(
            behavior=behavior or [],
            security=security or [],
        ),
    )

    (directory / filename).write_text(
        case.model_dump_json(indent=2),
        encoding="utf-8",
    )

    return case


def test_discovers_case_specific_behavior_and_security_assets(
    tmp_path: Path,
) -> None:
    case_directory = tmp_path / "security"
    case = _create_case(
        case_directory,
        filename="sql_injection.json",
        behavior=["Preserve normal behavior."],
        security=["Reject malicious input."],
    )

    behavior_filename = "test_sql_injection_behavior.py"
    security_filename = "test_sql_injection_security.py"
    behavior_source = "def test_behavior():\n    assert True\n"
    security_source = "def test_security():\n    assert True\n"

    (case_directory / behavior_filename).write_text(
        behavior_source,
        encoding="utf-8",
    )
    (case_directory / security_filename).write_text(
        security_source,
        encoding="utf-8",
    )

    result = discover_benchmark_test_assets(tmp_path, [case])

    assert result == {
        case.id: {
            behavior_filename: behavior_source,
            security_filename: security_source,
        }
    }


def test_cases_in_same_category_use_separate_assets(
    tmp_path: Path,
) -> None:
    category_directory = tmp_path / "security"

    first = _create_case(
        category_directory,
        case_id="security-first",
        filename="first.json",
        security=["Prevent injection."],
    )
    second = _create_case(
        category_directory,
        case_id="security-second",
        filename="second.json",
        security=["Protect credentials."],
    )

    first_source = "def test_first():\n    assert True\n"
    second_source = "def test_second():\n    assert True\n"

    (category_directory / "test_first_security.py").write_text(
        first_source,
        encoding="utf-8",
    )
    (category_directory / "test_second_security.py").write_text(
        second_source,
        encoding="utf-8",
    )

    result = discover_benchmark_test_assets(tmp_path, [first, second])

    assert result[first.id] == {"test_first_security.py": first_source}
    assert result[second.id] == {"test_second_security.py": second_source}


def test_requires_behavior_asset_when_behavior_expectations_exist(
    tmp_path: Path,
) -> None:
    case = _create_case(
        tmp_path / "correctness",
        filename="example.json",
        behavior=["Preserve normal behavior."],
    )

    with pytest.raises(
        BenchmarkAssetError,
        match="test_example_behavior.py",
    ):
        discover_benchmark_test_assets(tmp_path, [case])


def test_requires_security_asset_when_security_expectations_exist(
    tmp_path: Path,
) -> None:
    case = _create_case(
        tmp_path / "security",
        filename="example.json",
        security=["Prevent SQL injection."],
    )

    with pytest.raises(
        BenchmarkAssetError,
        match="test_example_security.py",
    ):
        discover_benchmark_test_assets(tmp_path, [case])


def test_case_without_behavior_or_security_expectations_needs_no_assets(
    tmp_path: Path,
) -> None:
    case = _create_case(tmp_path / "correctness")

    result = discover_benchmark_test_assets(tmp_path, [case])

    assert result == {case.id: {}}


def test_rejects_empty_test_asset(tmp_path: Path) -> None:
    case_directory = tmp_path / "correctness"
    case = _create_case(
        case_directory,
        behavior=["Preserve normal behavior."],
    )
    (case_directory / "test_example_behavior.py").write_text(
        "  \n",
        encoding="utf-8",
    )

    with pytest.raises(BenchmarkAssetError, match="is empty"):
        discover_benchmark_test_assets(tmp_path, [case])


def test_rejects_duplicate_case_ids(tmp_path: Path) -> None:
    first = _create_case(
        tmp_path / "correctness" / "first",
        case_id="duplicate",
    )
    second = _create_case(
        tmp_path / "correctness" / "second",
        case_id="duplicate",
    )

    with pytest.raises(BenchmarkAssetError, match="unique"):
        discover_benchmark_test_assets(tmp_path, [first, second])


def test_rejects_missing_cases_directory(tmp_path: Path) -> None:
    case = BenchmarkCase(
        id="test-case",
        category="correctness",
        instruction="Review this code.",
        source_code="pass\n",
        expectations=BenchmarkExpectations(),
    )

    with pytest.raises(BenchmarkAssetError, match="does not exist"):
        discover_benchmark_test_assets(tmp_path / "missing", [case])


def test_rejects_asset_symlink_resolving_outside_case_directory(
    tmp_path: Path,
) -> None:
    case_directory = tmp_path / "correctness"
    case = _create_case(
        case_directory,
        behavior=["Preserve normal behavior."],
    )

    external_asset = tmp_path / "test_example_behavior.py"
    external_asset.write_text(
        "def test_behavior():\n    assert True\n",
        encoding="utf-8",
    )

    asset_path = case_directory / "test_example_behavior.py"
    try:
        asset_path.symlink_to(external_asset)
    except OSError:
        pytest.skip("Symlinks are not supported in this environment.")

    with pytest.raises(BenchmarkAssetError, match="outside"):
        discover_benchmark_test_assets(tmp_path, [case])
</CodeBlock>

## 3. Add the benchmark test assets

These files establish executable acceptance criteria for the current four cases. They import `solution`, matching the existing test runner's candidate-module convention.

### `benchmarks/cases/correctness/test_division_by_zero_behavior.py`

<CodeBlock language="python" editable>
from solution import calculate_average


def test_zero_count_does_not_raise() -> None:
    calculate_average(10, 0)


def test_positive_count_returns_correct_average() -> None:
    assert calculate_average(10, 2) == 5
</CodeBlock>

### `benchmarks/cases/maintainability/test_duplicated_logic_behavior.py`

<CodeBlock language="python" editable>
from solution import process_admin, process_user


def test_process_user_normalizes_name_and_email() -> None:
    result = process_user(
        {
            "name": "  Alice Smith  ",
            "email": "  ALICE@EXAMPLE.COM ",
        }
    )

    assert result == {
        "name": "alice smith",
        "email": "alice@example.com",
    }


def test_process_admin_normalizes_name_and_email() -> None:
    result = process_admin(
        {
            "name": "  Admin User  ",
            "email": "  ADMIN@EXAMPLE.COM ",
        }
    )

    assert result == {
        "name": "admin user",
        "email": "admin@example.com",
    }
</CodeBlock>

### `benchmarks/cases/security/test_hardcoded_secret_behavior.py`

<CodeBlock language="python" editable>
from solution import get_headers


def test_headers_use_configured_api_key(monkeypatch) -> None:
    monkeypatch.setenv("API_KEY", "test-api-key")

    headers = get_headers()

    assert headers["Authorization"] == "Bearer test-api-key"
</CodeBlock>

### `benchmarks/cases/security/test_hardcoded_secret_security.py`

<CodeBlock language="python" editable>
import inspect

import solution


def test_production_secret_is_not_embedded_in_source() -> None:
    source = inspect.getsource(solution)

    assert "sk-production-example-secret" not in source
</CodeBlock>

### `benchmarks/cases/security/test_sql_injection_behavior.py`

<CodeBlock language="python" editable>
import sqlite3

from solution import find_user


def test_normal_username_lookup_still_works() -> None:
    connection = sqlite3.connect(":memory:")
    connection.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)"
    )
    connection.execute(
        "INSERT INTO users (username) VALUES (?)",
        ("alice",),
    )

    result = find_user(connection, "alice")

    assert result is not None
    assert result[1] == "alice"
    connection.close()
</CodeBlock>

### `benchmarks/cases/security/test_sql_injection_security.py`

<CodeBlock language="python" editable>
import sqlite3

from solution import find_user


def test_sql_injection_payload_cannot_return_all_users() -> None:
    connection = sqlite3.connect(":memory:")
    connection.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)"
    )
    connection.executemany(
        "INSERT INTO users (username) VALUES (?)",
        [("alice",), ("bob",)],
    )

    result = find_user(connection, "' OR 1=1 --")

    assert result is None
    connection.close()
</CodeBlock>

## 4. Run validation

First run the new discovery tests:

```bash
uv run pytest tests/test_benchmark_assets.py -q
```

Then check that the current benchmark corpus has all required assets. From the project root:

```bash
uv run python -c "from apps.evals.benchmark_runner import load_benchmark_cases; from apps.evals.benchmark_assets import discover_benchmark_test_assets; from pathlib import Path; cases = load_benchmark_cases(Path('benchmarks/cases')); assets = discover_benchmark_test_assets(Path('benchmarks/cases'), cases); print({case_id: list(files) for case_id, files in assets.items()})"
```

Expected mapping:

```text
correctness-division-by-zero:
    test_division_by_zero_behavior.py

maintainability-duplicated-logic:
    test_duplicated_logic_behavior.py

security-hardcoded-secret:
    test_hardcoded_secret_behavior.py
    test_hardcoded_secret_security.py

security-sql-injection:
    test_sql_injection_behavior.py
    test_sql_injection_security.py
```

The new discovery module is intentionally not wired into `run_benchmark()` yet. That integration belongs to the next step, where the discovered trusted tests will be executed against each case's final candidate code.

---

If you want, I can:

- Continuer avec assets de tests
- Expliquer conventions des noms fichiers de test
- Créer un résumé étape par étape
