"""
Shared orchestration for scheduled mutual-fund sync Lambdas.
"""
import logging
import math
import os
import time
from datetime import datetime
from typing import Dict, List

from services.amfi_service import AmfiService


logger = logging.getLogger(__name__)


DEFAULT_PARTITION_WEIGHTS = (20, 40, 40)


def fetch_all_scheme_codes(amfi_service: AmfiService) -> List[str]:
    """Load the full scheme universe once for deterministic partitioning."""
    items: List[Dict] = []
    scan_kwargs = {"ProjectionExpression": "scheme_code"}

    while True:
        response = amfi_service.table.scan(**scan_kwargs)
        items.extend(response.get("Items", []))
        if "LastEvaluatedKey" not in response:
            break
        scan_kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]

    codes = sorted(
        {
            str(item.get("scheme_code")).strip()
            for item in items
            if item.get("scheme_code") is not None
        }
    )
    return codes


def partition_scheme_codes(
    scheme_codes: List[str],
    partition_index: int,
    partition_count: int,
) -> List[str]:
    if partition_count < 1:
        raise ValueError("partition_count must be >= 1")
    if partition_index < 0 or partition_index >= partition_count:
        raise ValueError("partition_index must be within the partition range")
    return [
        code for idx, code in enumerate(sorted(scheme_codes))
        if idx % partition_count == partition_index
    ]


def partition_scheme_codes_weighted(
    scheme_codes: List[str],
    partition_index: int,
    partition_weights: List[int],
) -> List[str]:
    if not partition_weights:
        raise ValueError("partition_weights must not be empty")

    partition_count = len(partition_weights)
    if partition_index < 0 or partition_index >= partition_count:
        raise ValueError("partition_index must be within the partition range")

    total_weight = sum(max(0, int(weight)) for weight in partition_weights)
    if total_weight <= 0:
        raise ValueError("partition_weights must sum to a positive value")

    ordered_codes = sorted(scheme_codes)
    total_codes = len(ordered_codes)
    if total_codes == 0:
        return []

    normalized_weights = [max(0, int(weight)) / total_weight for weight in partition_weights]
    boundaries = []
    running_total = 0
    for idx, weight in enumerate(normalized_weights):
        if idx == partition_count - 1:
            boundaries.append(total_codes)
            continue
        running_total += weight
        boundaries.append(round(total_codes * running_total))

    start = 0 if partition_index == 0 else boundaries[partition_index - 1]
    end = boundaries[partition_index]
    return ordered_codes[start:end]


def wait_for_partitions(
    amfi_service: AmfiService,
    run_token: str,
    expected_total: int,
    timeout_seconds: int,
    poll_seconds: int,
) -> Dict[str, int]:
    """Wait until all partitions have stamped the current run token."""
    deadline = time.time() + max(0, timeout_seconds)
    completed = 0
    poll_count = 0

    while time.time() <= deadline:
        poll_count += 1
        completed = 0
        scan_kwargs = {
            "ProjectionExpression": "scheme_code, last_metric_sync_run",
        }
        items: List[Dict] = []

        while True:
            response = amfi_service.table.scan(**scan_kwargs)
            items.extend(response.get("Items", []))
            if "LastEvaluatedKey" not in response:
                break
            scan_kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]

        completed = sum(
            1 for item in items
            if str(item.get("last_metric_sync_run") or "") == run_token
        )
        if completed >= expected_total:
            return {"completed": completed, "poll_count": poll_count, "timed_out": 0}
        time.sleep(max(1, poll_seconds))

    return {"completed": completed, "poll_count": poll_count, "timed_out": 1}


def run_partitioned_sync(
    partition_index: int,
    partition_count: int,
    *,
    sync_nav: bool,
    sync_category_averages: bool,
) -> Dict:
    amfi_service = AmfiService()
    run_token = os.getenv("AMFI_SYNC_RUN_TOKEN") or datetime.utcnow().strftime("%Y%m%d")
    metrics_chunk_size = max(1, int(os.getenv("AMFI_METRIC_SYNC_CHUNK_SIZE", "200")))
    partition_weights = [
        int(part.strip())
        for part in os.getenv(
            "AMFI_PARTITION_WEIGHTS",
            ",".join(str(weight) for weight in DEFAULT_PARTITION_WEIGHTS),
        ).split(",")
        if part.strip()
    ]

    logger.info(
        "Starting partitioned sync: partition=%s/%s run_token=%s sync_nav=%s sync_category_averages=%s",
        partition_index,
        partition_count,
        run_token,
        sync_nav,
        sync_category_averages,
    )

    if sync_nav:
        logger.info("Stage 1: syncing latest AMFI NAV snapshot")
        success = amfi_service.sync_amfi_data()
        if not success:
            raise RuntimeError("AMFI data sync failed")

    scheme_codes = fetch_all_scheme_codes(amfi_service)
    if not scheme_codes:
        return {
            "status": "success",
            "message": "No funds found.",
            "partition_index": partition_index,
            "partition_count": partition_count,
            "processed_funds": 0,
            "category_updates": 0,
        }

    if len(partition_weights) == partition_count:
        assigned_codes = partition_scheme_codes_weighted(
            scheme_codes,
            partition_index,
            partition_weights,
        )
        logger.info("Using weighted partition split: %s", partition_weights)
    else:
        assigned_codes = partition_scheme_codes(scheme_codes, partition_index, partition_count)
        logger.warning(
            "Falling back to even partitioning because weight count %s did not match partition count %s",
            len(partition_weights),
            partition_count,
        )
    total_assigned = len(assigned_codes)
    logger.info(
        "Stage 2: processing %s of %s schemes for partition %s",
        total_assigned,
        len(scheme_codes),
        partition_index,
    )

    processed_funds = 0
    total_chunks = max(1, math.ceil(total_assigned / metrics_chunk_size))
    for chunk_number, chunk_start in enumerate(range(0, total_assigned, metrics_chunk_size), start=1):
        chunk = assigned_codes[chunk_start:chunk_start + metrics_chunk_size]
        amfi_service.sync_metrics_for_funds(
            chunk,
            run_token=run_token,
            partition_index=partition_index,
        )
        processed_funds += len(chunk)
        logger.info(
            "Partition %s progress: chunk %s/%s, processed %s/%s funds",
            partition_index,
            chunk_number,
            total_chunks,
            processed_funds,
            total_assigned,
        )

    category_updates = 0
    wait_result = None
    if sync_category_averages:
        logger.info("Stage 3: persisting category averages for all funds on the last scheduled handler")
        category_updates = amfi_service.sync_category_averages_to_funds()

    return {
        "status": "success",
        "message": "Scheduled sync completed.",
        "partition_index": partition_index,
        "partition_count": partition_count,
        "total_funds": len(scheme_codes),
        "assigned_funds": total_assigned,
        "processed_funds": processed_funds,
        "category_updates": category_updates,
        "run_token": run_token,
        "wait_result": wait_result,
    }
