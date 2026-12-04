# Autonomous GitHub Code Review Agent

An AI-powered pull request reviewer built with FastAPI, LangGraph, PostgreSQL/pgvector, Redis, and ARQ. GitHub webhooks are authenticated and queued for background review; review findings are posted to the pull request.

## Architecture

```mermaid
flowchart LR
    GH[GitHub pull_request webhook] -->|HMAC-SHA256| API[FastAPI webhook]
    API -->|enqueue job| Redis[(Redis)]
    Redis --> Worker[ARQ background worker]
    Worker --> Graph[LangGraph PR review]
    Graph --> Tree[Fetch repository tree]
    Tree --> Context[Per-file context selection]
    Context --> RAG[Hybrid retrieval]
    RAG --> PG[(PostgreSQL + pgvector)]
    RAG --> Embed[LiteLLM-compatible embeddings]
    Context --> Review[Parallel file reviews]
    Review --> Synthesis[Cross-file synthesis]
    Synthesis --> GitHub[GitHub review comments]
    Archive[EC2 archive job] -->|boto3| S3[(Amazon S3 logs and artifacts)]
```

The worker indexes `README.md`, `CLAUDE.md`, and Markdown files below `docs/` at the PR head SHA. For each changed file, context selection combines relevant tree files with top-5 results from pgvector similarity and PostgreSQL full-text search. RAG is optional; when it is disabled or unavailable, tree-selected context remains available.

## Demo / Live Preview

![Pull request review demo](./docs/pr-review-demo.png)

The screenshot shows the review workflow and inline findings. The live deployment uses AWS EC2 with Docker Compose; see the deployment guide below for setup. No public endpoint is included in this repository.

## OpenRouter configuration

The default LiteLLM-compatible provider can use OpenRouter. Add your own credentials to the local `.env` file; never commit them:

```dotenv
LITELLM_API_KEY=your-openrouter-api-key
LITELLM_API_BASE=https://openrouter.ai/api/v1
```

RAG embeddings use the configured endpoint by default. Set `RAG_EMBEDDING_API_KEY`, `RAG_EMBEDDING_BASE_URL`, and `RAG_EMBEDDING_MODEL` only when you need to override the embedding configuration.

## Requirements

- Python 3.12 or 3.13 and [`uv`](https://docs.astral.sh/uv/)
- A LiteLLM-compatible chat endpoint (or configured alternative provider)
- A GitHub token or GitHub App credentials
- Docker Compose for the webhook deployment (starts Redis and PostgreSQL/pgvector)

## Local setup

1. Install dependencies and create your environment file:

   ```powershell
   uv sync --extra dev
   Copy-Item .env.example .env
   ```

2. Set `LITELLM_API_KEY`, `LITELLM_API_BASE`, and `GITHUB_TOKEN` in `.env`. For webhook use, configure `GITHUB_WEBHOOK_SECRET`. Set a strong `POSTGRES_PASSWORD`; the default example is for local setup only. To enable RAG, configure an embeddings model supported by your LiteLLM-compatible endpoint, or set `RAG_EMBEDDING_API_KEY`, `RAG_EMBEDDING_BASE_URL`, and `RAG_EMBEDDING_MODEL`.

3. Start the production-style local services:

   ```powershell
   docker compose up --build
   ```

   This starts the webhook API, ARQ worker, Redis queue, and pgvector database. The API accepts signed `pull_request` events for `opened` and `reopened` actions, enqueues the review, and returns `202 Accepted`. The worker runs the review asynchronously.

4. Configure the GitHub repository webhook to `https://<host>/webhook`, select **Pull requests** (`opened`, `reopened`), and use the same secret as `GITHUB_WEBHOOK_SECRET`. Put the service behind HTTPS; do not expose Redis or PostgreSQL publicly.

For GitHub App authentication, set `GITHUB_APP_ID` and `GITHUB_APP_PRIVATE_KEY` (PEM content or a mounted file path). GitHub App credentials are recommended for production installations.

### Run a review from a payload or CLI

```powershell
uv run python src/main.py tests/mock_input.json
```

Or call the entry point from Python:

```python
from main import run_review_from_payload

result = run_review_from_payload(
    repo_name="my-repo",
    owner="my-org",
    pr_number=42,
)
print(result.final_comment)
```

## Configuration

| Variable | Purpose |
|---|---|
| `LITELLM_API_KEY`, `LITELLM_API_BASE` | Chat and default embedding endpoint credentials |
| `GITHUB_TOKEN` | GitHub PAT fallback |
| `GITHUB_WEBHOOK_SECRET` | Required webhook HMAC secret |
| `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY` | GitHub App authentication |
| `REDIS_URL` | ARQ queue URL; Compose sets the internal Redis address |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Compose PostgreSQL credentials |
| `RAG_EMBEDDING_API_KEY`, `RAG_EMBEDDING_BASE_URL`, `RAG_EMBEDDING_MODEL` | Optional embedding overrides |
| `REVIEW_FORKS` | Whether to review pull requests from forks (default: false) |
| `LOG_LEVEL` | Application log level |

See [.env.example](./.env.example) for the full configuration template.

## Continuous integration

GitHub Actions runs on every push and pull request. The workflow installs locked dependencies, runs Ruff, executes unit and integration tests, and builds the Docker image:

```powershell
uv run ruff check src/ tests/ entrypoints/ aws/
uv run pytest
docker build -t pr-review:local .
```

## Tests

```powershell
uv run pytest                 # all unit and integration tests
uv run pytest tests/unit/     # unit tests
uv run pytest tests/integration/
uv run ruff check src/ tests/ entrypoints/ aws/
```

## Benchmark metrics

This repository does not currently contain a repeatable production review benchmark or measurements from a deployed instance. Review latency, throughput, and cost are therefore **not measured**; CI test duration is not a substitute for review performance.

| Metric | Current result |
|---|---|
| Local validation snapshot | 120 tests passed in 1.28 s; environment-specific, not an application benchmark |
| Review latency (p50 / p95) | Not measured |
| Reviews per minute | Not measured |
| LLM tokens and cost per review | Not measured |
| Retrieval latency and relevant-hit rate | Not measured |

For comparable results, record at least 30 representative PR runs with the model/provider, changed-file count, indexed chunk count, cache state, total duration, retrieval duration, token usage, and cost. Report p50/p95 latency and throughput alongside the test workload; do not compare runs with different providers or PR sizes as if they were equivalent.

## AWS EC2 Docker deployment

The deployment guide covers running the webhook API and worker with Docker Compose on EC2, setting up HTTPS and instance permissions, and keeping Redis and PostgreSQL private. It also documents optional S3 archival for host-collected logs and review artifacts.

See the [AWS EC2 and S3 deployment guide](./aws/README.md) for the full setup.

## Repository layout

```text
entrypoints/webhook.py     HMAC validation and Redis job enqueueing
src/worker.py              ARQ worker invoking the review entry point
src/graph/                 LangGraph fan-out/fan-in orchestration
src/nodes/                 Graph nodes, including tree and RAG context
src/services/rag_service.py Markdown chunking and hybrid pgvector search
src/services/github.py     GitHub API integration
aws/                       EC2 deployment and S3 archive utility
tests/                     Unit and integration tests
```
