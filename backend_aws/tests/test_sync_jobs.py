import os

from sync_jobs import (
    partition_scheme_codes,
    partition_scheme_codes_weighted,
    run_partitioned_sync,
    wait_for_partitions,
)


class FakeTable:
    def __init__(self, items):
        self.items = items

    def scan(self, **kwargs):
        projection = kwargs.get("ProjectionExpression")
        if projection:
            fields = [field.strip() for field in projection.split(",")]
            projected_items = []
            for item in self.items:
                projected_items.append({field: item[field] for field in fields if field in item})
            return {"Items": projected_items}
        return {"Items": list(self.items)}


class FakeAmfiService:
    table_items = []

    def __init__(self):
        self.table = FakeTable(self.table_items)
        self.synced_nav = False
        self.metric_calls = []
        self.category_synced = False

    def sync_amfi_data(self):
        self.synced_nav = True
        return True

    def sync_metrics_for_funds(self, scheme_codes, run_token=None, partition_index=None):
        self.metric_calls.append((list(scheme_codes), run_token, partition_index))
        for code in scheme_codes:
            for item in self.table.items:
                if item.get("scheme_code") == code:
                    item["last_metric_sync_run"] = run_token
                    item["last_metric_sync_partition"] = partition_index

    def sync_category_averages_to_funds(self):
        self.category_synced = True
        return len(self.table.items)


def test_partition_scheme_codes_even_split():
    codes = ["1004", "1002", "1001", "1003", "1005"]

    assert partition_scheme_codes(codes, 0, 2) == ["1001", "1003", "1005"]
    assert partition_scheme_codes(codes, 1, 2) == ["1002", "1004"]


def test_partition_scheme_codes_three_way_split():
    codes = ["1006", "1004", "1002", "1001", "1003", "1005", "1007"]

    assert partition_scheme_codes(codes, 0, 3) == ["1001", "1004", "1007"]
    assert partition_scheme_codes(codes, 1, 3) == ["1002", "1005"]
    assert partition_scheme_codes(codes, 2, 3) == ["1003", "1006"]


def test_partition_scheme_codes_weighted_split():
    codes = [f"{idx:04d}" for idx in range(1, 11)]

    assert partition_scheme_codes_weighted(codes, 0, [20, 40, 40]) == ["0001", "0002"]
    assert partition_scheme_codes_weighted(codes, 1, [20, 40, 40]) == ["0003", "0004", "0005", "0006"]
    assert partition_scheme_codes_weighted(codes, 2, [20, 40, 40]) == ["0007", "0008", "0009", "0010"]


def test_wait_for_partitions_finishes_without_timeout():
    fake_service = FakeAmfiService()
    fake_service.table = FakeTable([
        {"scheme_code": "1", "last_metric_sync_run": "20260313"},
        {"scheme_code": "2", "last_metric_sync_run": "20260313"},
    ])

    result = wait_for_partitions(
        fake_service,
        run_token="20260313",
        expected_total=2,
        timeout_seconds=1,
        poll_seconds=1,
    )

    assert result["completed"] == 2
    assert result["timed_out"] == 0


def test_run_partitioned_sync_processes_only_assigned_partition(monkeypatch):
    FakeAmfiService.table_items = [
        {"scheme_code": "1001"},
        {"scheme_code": "1002"},
        {"scheme_code": "1003"},
        {"scheme_code": "1004"},
        {"scheme_code": "1005"},
        {"scheme_code": "1006"},
    ]

    monkeypatch.setattr("sync_jobs.AmfiService", FakeAmfiService)
    monkeypatch.setenv("AMFI_SYNC_RUN_TOKEN", "20260313")
    monkeypatch.setenv("AMFI_METRIC_SYNC_CHUNK_SIZE", "2")
    monkeypatch.setenv("AMFI_PARTITION_WEIGHTS", "20,40,40")
    monkeypatch.setenv("AMFI_PARTITION_WAIT_TIMEOUT_SECONDS", "60")
    monkeypatch.setenv("AMFI_PARTITION_WAIT_POLL_SECONDS", "5")

    result = run_partitioned_sync(
        partition_index=1,
        partition_count=3,
        sync_nav=False,
        sync_category_averages=False,
    )

    assert result["processed_funds"] == 2
    assert result["assigned_funds"] == 2
    assert result["partition_index"] == 1
    assert result["category_updates"] == 0

    processed_codes = sorted(
        item["scheme_code"]
        for item in FakeAmfiService.table_items
        if item.get("last_metric_sync_partition") == 1
    )
    assert processed_codes == ["1003", "1004"]

    os.environ.pop("AMFI_SYNC_RUN_TOKEN", None)
