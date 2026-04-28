"""
Primary Lambda handler for scheduled AMFI synchronization.
"""
import logging
import os

from dotenv import load_dotenv

from sync_jobs import run_partitioned_sync


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

if logging.getLogger().hasHandlers():
    logging.getLogger().setLevel(logging.INFO)

load_dotenv()

if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
    os.environ.pop("AWS_PROFILE", None)
    os.environ["DEBUG"] = "False"


def handler(event, context):
    logger.info("Scheduled AMFI sync started on primary partition")
    try:
        return run_partitioned_sync(
            partition_index=0,
            partition_count=3,
            sync_nav=True,
            sync_category_averages=False,
        )
    except Exception as exc:
        logger.exception("Critical error during primary scheduled sync: %s", exc)
        return {"status": "error", "message": str(exc), "partition_index": 0}


if __name__ == "__main__":
    print(handler(None, None))
