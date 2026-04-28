import asyncio
import sys
import unittest
from pathlib import Path

from fastapi.testclient import TestClient


class _StubAnalyticsService:
    async def compare_funds(self, fund_ids, period="3Y", metrics=None, benchmark_id=None):
        return {
            "status": "success",
            "period": period,
            "comparison": {fid: {"cagr": 0.1} for fid in fund_ids},
            "benchmark_id": benchmark_id,
        }

    async def run_advanced_screen(self, category=None, rules=None, limit=50, sort_by=None, sort_order="desc"):
        return {
            "status": "success",
            "count": 1,
            "total_matches": 1,
            "funds": [{"scheme_code": "100001", "scheme_name": "Test Fund"}],
            "applied_rules": rules or [],
        }

    async def get_rolling_analysis(self, scheme_code, period_years=3, period_months=None, period_label=None, frequency="daily"):
        return {
            "status": "success",
            "scheme_code": scheme_code,
            "period_years": period_years,
            "period_months": period_months,
            "period_label": period_label,
            "frequency": frequency,
            "rolling_returns": [0.1, 0.12],
            "metrics": {"mean_rolling_return": 0.11, "median_rolling_return": 0.11},
        }

    async def get_benchmark_comparison(self, scheme_code, benchmark_id=None, period=None, frequency="annual"):
        return {
            "status": "success",
            "scheme_code": scheme_code,
            "benchmark_code": benchmark_id or "NIFTY50",
            "period": period,
            "frequency": frequency,
            "metrics": {
                "excess_return": 0.02,
                "outperform_years": 3,
                "total_years": 5,
                "outperformance_ratio": 0.6,
            },
        }


class TestPhase1AnalyticsEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        repo_root = Path(__file__).resolve().parents[2]
        backend_root = repo_root / "backend_aws"
        sys.path.insert(0, str(backend_root))

        import main as main_module  # noqa: E402

        cls.main = main_module
        cls.main.app.router.on_startup.clear()
        cls.main.app.router.on_shutdown.clear()
        cls.main.amfi_service = object()
        cls.main.analytics_service = _StubAnalyticsService()
        cls.client = TestClient(cls.main.app)

    def test_compare_endpoint(self):
        payload = {
            "fund_ids": ["120503", "102885"],
            "period": "3Y",
            "metrics": ["cagr", "sharpe_ratio", "max_drawdown"],
        }
        resp = self.client.post("/api/v1/analytics/compare", json=payload)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "success")
        self.assertIn("comparison", body)

    def test_screen_endpoint(self):
        payload = {
            "category": "Equity",
            "rules": [{"metric": "aum", "operator": ">", "value": 500}],
            "limit": 20,
            "sort_by": "cagr",
            "sort_order": "desc",
        }
        resp = self.client.post("/api/v1/analytics/screen", json=payload)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "success")
        self.assertIn("funds", body)

    def test_rolling_return_endpoint(self):
        payload = {"fund_id": "120503", "rolling_period_years": 3, "frequency": "daily"}
        resp = self.client.post("/api/v1/analytics/rolling-return", json=payload)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "success")
        self.assertIn("rolling_returns", body)

    def test_benchmark_outperformance_endpoint(self):
        payload = {
            "fund_id": "120503",
            "benchmark_id": "NIFTY500",
            "period": "5Y",
            "frequency": "annual",
        }
        resp = self.client.post("/api/v1/analytics/benchmark-outperformance", json=payload)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["status"], "success")
        self.assertIn("metrics", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
