import asyncio
import logging

from arq.connections import RedisSettings

from config.settings import settings
from main import run_review_from_payload
from services.github_app import get_installation_access_token

logger = logging.getLogger(__name__)


async def run_review_job(
    ctx: dict,
    repo_name: str,
    owner: str,
    pr_number: int,
    installation_id: int | None,
) -> None:
    """Run one queued pull request review outside the webhook process."""
    del ctx
    token = get_installation_access_token(installation_id) if installation_id else None
    await asyncio.to_thread(
        run_review_from_payload,
        repo_name=repo_name,
        owner=owner,
        pr_number=pr_number,
        github_token=token,
    )
    logger.info("Finished review process for %s/%s#%d", owner, repo_name, pr_number)


class WorkerSettings:
    functions = [run_review_job]
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    max_jobs = settings.max_concurrent_llm_calls
