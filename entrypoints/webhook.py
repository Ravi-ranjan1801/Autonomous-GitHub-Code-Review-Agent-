import hashlib
import hmac
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from config.settings import settings

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

logger = logging.getLogger(__name__)

REVIEW_TRIGGER_ACTIONS = {"opened", "reopened"}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create and close the Redis queue connection with the web application."""
    app.state.redis_pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    try:
        yield
    finally:
        app.state.redis_pool.close()


app = FastAPI(title="PR Review Bot Webhook", lifespan=lifespan)


def _verify_signature(payload_body: bytes, signature_header: str) -> bool:
    """Verify the GitHub webhook HMAC-SHA256 signature."""
    if not settings.github_webhook_secret:
        raise HTTPException(status_code=500, detail="GITHUB_WEBHOOK_SECRET not configured")

    expected = (
        "sha256="
        + hmac.new(
            settings.github_webhook_secret.encode("utf-8"),
            payload_body,
            hashlib.sha256,
        ).hexdigest()
    )
    return hmac.compare_digest(expected, signature_header)


@app.post("/webhook")
async def handle_webhook(
    request: Request,
    x_hub_signature_256: str = Header(default=""),
    x_github_event: str = Header(default=""),
) -> dict:
    """Verify and enqueue supported GitHub pull request webhook events."""
    body = await request.body()

    logger.info(
        "Webhook request: event=%s signature=%s content_length=%d",
        x_github_event,
        "present" if x_hub_signature_256 else "missing",
        len(body),
    )

    if not _verify_signature(body, x_hub_signature_256):
        logger.warning("Signature verification failed for event=%s", x_github_event)
        raise HTTPException(status_code=401, detail="Invalid signature")

    if x_github_event != "pull_request":
        return {"status": "ignored", "reason": f"event '{x_github_event}' not handled"}

    try:
        payload = json.loads(body)
        action = payload.get("action", "")
        if action not in REVIEW_TRIGGER_ACTIONS:
            return {"status": "ignored", "reason": f"action '{action}' not handled"}

        pr = payload["pull_request"]
        repo = payload["repository"]
        installation_id = payload.get("installation", {}).get("id")
        repo_name = repo["name"]
        owner = repo["owner"]["login"]
        pr_number = pr["number"]
        base_repo = pr.get("base", {}).get("repo", {}).get("full_name")
        head_repo_data = pr.get("head", {}).get("repo")
        head_repo = head_repo_data.get("full_name") if head_repo_data else base_repo
    except (AttributeError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Malformed pull request webhook payload") from exc

    if base_repo and head_repo and head_repo != base_repo and not settings.review_forks:
        logger.info("Ignoring fork PR: %s → %s", head_repo, base_repo)
        return {"status": "ignored", "reason": "fork PR not reviewed"}

    logger.info("Webhook received: %s/%s#%d action=%s", owner, repo_name, pr_number, action)
    job_id = f"review:{owner}/{repo_name}#{pr_number}"

    try:
        job = await request.app.state.redis_pool.enqueue_job(
            "run_review_job",
            repo_name,
            owner,
            pr_number,
            installation_id,
            _job_id=job_id,
        )
    except Exception as exc:
        logger.exception("Failed to enqueue review job %s", job_id)
        raise HTTPException(status_code=503, detail="Review queue unavailable") from exc

    if job is None:
        logger.info("Review job already queued or running: %s", job_id)
    return JSONResponse(
        status_code=202,
        content={"status": "accepted", "repo": f"{owner}/{repo_name}", "pr": pr_number},
    )


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


def run_server() -> None:
    """Run the webhook server (callable from CLI)."""
    import uvicorn

    uvicorn.run(
        "entrypoints.webhook:app",
        host=settings.webhook_host,
        port=settings.webhook_port,
        reload=True,
    )


if __name__ == "__main__":
    run_server()
