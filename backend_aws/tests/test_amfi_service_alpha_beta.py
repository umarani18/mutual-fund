import sys
import unittest
from decimal import Decimal
from pathlib import Path


class _MockTable:
    def __init__(self):
        self.calls = []

    def update_item(self, **kwargs):
        self.calls.append(kwargs)
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}


class TestAmfiServiceAlphaBeta(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        repo_root = Path(__file__).resolve().parents[2]
        backend_root = repo_root / "backend_aws"
        sys.path.insert(0, str(backend_root))

        from services.amfi_service import AmfiService  # noqa: E402

        cls.AmfiService = AmfiService

    def _build_service(self):
        service = self.AmfiService.__new__(self.AmfiService)
        service.RISK_FREE_RATE = 0.0
        service.MIN_ALPHA_BETA_POINTS = 2
        service._cache = {}
        service._daily_nav_cache = {"fetched_at": 0.0, "items": None}
        service.table = _MockTable()
        return service

    def _sample_series(self):
        return [
            {"nav_date": "2024-01-01", "nav_value": 100.0},
            {"nav_date": "2024-06-01", "nav_value": 108.0},
            {"nav_date": "2025-01-01", "nav_value": 121.0},
        ]

    def test_compute_fund_metrics_prefers_api_alpha_beta(self):
        service = self._build_service()
        service.get_api_metric_snapshot = lambda scheme_code: {
            "alpha": 1.23,
            "beta": 0.87,
            "expense_ratio": None,
            "portfolio_turnover": None,
        }
        service._calculate_alpha_beta = lambda **kwargs: {"alpha": 9.99, "beta": 9.99}

        result = service.compute_fund_metrics(
            self._sample_series(),
            scheme_code="100001",
            category="Large Cap",
            benchmark_hint="NIFTY50_TRI",
        )

        self.assertEqual(result["alpha"], 1.23)
        self.assertEqual(result["beta"], 0.87)

    def test_compute_fund_metrics_calculates_missing_alpha_beta(self):
        service = self._build_service()
        service.get_api_metric_snapshot = lambda scheme_code: {
            "alpha": None,
            "beta": None,
            "expense_ratio": None,
            "portfolio_turnover": None,
        }
        service._calculate_alpha_beta = lambda **kwargs: {"alpha": 2.34, "beta": 1.11}

        result = service.compute_fund_metrics(
            self._sample_series(),
            scheme_code="100001",
            category="Large Cap",
            benchmark_hint="NIFTY50_TRI",
        )

        self.assertEqual(result["alpha"], 2.34)
        self.assertEqual(result["beta"], 1.11)

    def test_sync_metrics_for_funds_persists_alpha_beta_to_dynamodb(self):
        service = self._build_service()
        service.fetch_nav_timeseries = lambda code: self._sample_series()
        service.get_fund_master = lambda code: {
            "scheme_name": "Test Fund",
            "category": "Large Cap",
            "benchmark": "NIFTY 50 Total Return Index",
            "amc_name": "Test AMC",
            "nav": 121.0,
            "risk_level": "high",
        }
        service.compute_fund_metrics = lambda *args, **kwargs: {
            "updated_at": "2026-03-11T00:00:00",
            "alpha": 1.5,
            "beta": 0.95,
            "std_dev": 0.20,
            "expense_ratio": 0.55,
            "portfolio_turnover": 0.31,
        }
        service.get_estimated_aum = lambda **kwargs: {"status": "unavailable"}

        service.sync_metrics_for_funds(["100001"])

        self.assertEqual(len(service.table.calls), 1)
        call = service.table.calls[0]
        self.assertIn("alpha=:a", call["UpdateExpression"])
        self.assertIn("beta=:b", call["UpdateExpression"])
        self.assertEqual(call["ExpressionAttributeValues"][":a"], Decimal("1.5"))
        self.assertEqual(call["ExpressionAttributeValues"][":b"], Decimal("0.95"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
