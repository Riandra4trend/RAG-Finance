"""Run an ingestion job from the command line (e.g. from cron for scheduled syncs).

Examples::

    python -m backend.scripts.ingest update
    python -m backend.scripts.ingest initialize --sources bi_jdih ojk_regulasi --limit 25
    python -m backend.scripts.ingest retry_failed
    python -m backend.scripts.ingest update --full-scan      # also detects removed documents

Tax first on a quota-limited embedding key (e.g. the Gemini free tier, about 1,000 texts
a day): retry what failed, then crawl DJP before the other sources. ``--wait-for-quota``
sleeps until the daily quota resets (midnight Pacific) instead of stopping, so an
unattended crawl continues by itself day after day::

    python -m backend.scripts.ingest retry_failed
    python -m backend.scripts.ingest initialize --sources djp_peraturan --wait-for-quota
    python -m backend.scripts.ingest initialize --wait-for-quota
"""

import argparse
import asyncio
import json

from backend.config.settings import get_settings
from backend.db.models import IngestionJob
from backend.db.session import get_database
from backend.embeddings import create_embedder
from backend.ingestion.service import JOB_TYPES, IngestionService
from backend.ingestion.storage import FileStorage
from backend.llm.openrouter import OpenRouterClient
from backend.logging.structured import configure_logging


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("job_type", choices=[job for job in JOB_TYPES if job != "upload"])
    parser.add_argument("--sources", nargs="*", help="Source keys (default: SOURCES_ENABLED)")
    parser.add_argument("--limit", type=int, help="Max documents per source (for trial runs)")
    parser.add_argument("--full-scan", action="store_true", help="Walk every listing page")
    parser.add_argument("--force", action="store_true", help="Reprocess even if files are unchanged")
    parser.add_argument(
        "--reprocess", action="store_true", help="Re-chunk and re-index already processed documents"
    )
    parser.add_argument(
        "--wait-for-quota",
        action="store_true",
        help="On a daily embedding quota, sleep until it resets (midnight Pacific) instead of stopping",
    )
    args = parser.parse_args()

    settings = get_settings()
    if args.wait_for_quota:
        settings = settings.model_copy(update={"embedding_daily_quota_action": "wait"})
    configure_logging(settings.log_level)
    database = get_database()
    llm = OpenRouterClient(settings, database=database)
    await llm.catalog()  # the keys added in Settings (LLM summaries use them)
    service = IngestionService(
        settings=settings,
        database=database,
        storage=FileStorage(settings.storage_dir),
        embedder=create_embedder(settings),
        llm_client=llm,
    )
    await service.mark_interrupted_jobs()
    params = {
        key: value
        for key, value in {
            "sources": args.sources,
            "max_documents_per_source": args.limit,
            "full_scan": args.full_scan or None,
            "force": (args.force or args.reprocess) or None,
            "reprocess": args.reprocess or None,
        }.items()
        if value
    }
    job = await service.create_job(args.job_type, params=params)
    print(f"Job {job.id} ({args.job_type}) started with params {params}")
    await service.run_job(job.id)
    async with database.session() as session:
        finished = await session.get(IngestionJob, job.id)
        assert finished is not None
        print(f"Status: {finished.status}")
        if finished.error_message:
            print(f"Error: {finished.error_message}")
        print(json.dumps(finished.progress, indent=2, default=str))
    await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
