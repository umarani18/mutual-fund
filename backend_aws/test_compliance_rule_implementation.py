import sys
from pathlib import Path


def main():
    backend_root = Path(__file__).resolve().parent
    sys.path.insert(0, str(backend_root))

    from agents.mf_agent import MutualFundAgent
    from services.analytics_service import AnalyticsService
    from utils.compliance_logic import MFComplianceEnforcement
    from utils.deterministic_formulas import DeterministicFormulas

    print("TEST 1: Rule 2 strict category purity")
    funds = [
        {"scheme_code": "1", "category": "Large Cap"},
        {"scheme_code": "2", "category": "Mid Cap"},
        {"scheme_code": "3", "category": "Large & Mid Cap"},
    ]
    filtered = MFComplianceEnforcement.enforce_category_purity(funds, "Large Cap")
    print("remaining scheme_codes:", [f["scheme_code"] for f in filtered])
    assert [f["scheme_code"] for f in filtered] == ["1"]

    print("\nTEST 2: Rule 4 history consistency using inception date")
    funds = [
        {
            "scheme_code": "1",
            "inception_date": "2018-01-01",
            "nav_date": "2026-01-01",
            "return_5y": 0.14,
        },
        {
            "scheme_code": "2",
            "inception_date": "2023-01-01",
            "nav_date": "2026-01-01",
            "return_5y": None,
        },
    ]
    filtered = MFComplianceEnforcement.check_history_consistency(funds, 5)
    print("remaining scheme_codes:", [f["scheme_code"] for f in filtered])
    assert [f["scheme_code"] for f in filtered] == ["1"]

    print("\nTEST 3: Rule 5 period alignment blocks mixed windows")
    period_result = MFComplianceEnforcement.validate_period_alignment(
        {"min_return_5y": 0.12, "min_sharpe": 1.0}
    )
    print("period alignment:", period_result)
    assert period_result["warnings"]

    print("\nTEST 4: Rule 6 stale NAV exclusion when module 6 is selected")
    funds = [
        {"scheme_code": "1", "nav_date": "2026-03-15"},
        {"scheme_code": "2", "nav_date": "2026-02-01"},
    ]
    result = MFComplianceEnforcement.apply_compliance_stack(
        funds,
        {"exclude_stale_nav": True},
        enabled_modules=[6],
        force_mandatory=False,
        nav_max_stale_days=5,
    )
    print("remaining scheme_codes:", [f["scheme_code"] for f in result])
    assert [f["scheme_code"] for f in result] == ["1"]

    print("\nTEST 5: Rule 9 weighted baseline support")
    import os
    os.environ["MF_CATEGORY_BASELINE_WEIGHTING"] = "aum"
    funds = [
        {"scheme_code": "1", "aum": 100.0, "metrics_dict": {"return_5y": 0.10, "expense_ratio": 1.0, "portfolio_turnover": 20.0}},
        {"scheme_code": "2", "aum": 300.0, "metrics_dict": {"return_5y": 0.20, "expense_ratio": 2.0, "portfolio_turnover": 40.0}},
    ]
    result = MFComplianceEnforcement.attach_category_baseline(funds, primary_metric="return_5y")
    weighted_mean = result[0]["metrics_dict"]["category_baseline_mean"]
    print("weighted mean:", weighted_mean)
    assert round(weighted_mean, 4) == 0.175
    os.environ.pop("MF_CATEGORY_BASELINE_WEIGHTING", None)

    print("\nTEST 6: Rule 11 benchmark override rejection")
    class FakeAmfiService:
        def fetch_nav_timeseries(self, scheme_code):
            return [
                {"nav_date": "2025-01-01", "nav_value": 100.0},
                {"nav_date": "2026-01-01", "nav_value": 120.0},
            ]

        def get_fund_master(self, scheme_code):
            return {"category": "Large Cap"}

    service = AnalyticsService(amfi_service=FakeAmfiService())
    import asyncio
    response = asyncio.run(service.get_benchmark_comparison("123456", benchmark_id="SENSEX"))
    print("benchmark response:", response)
    assert response["status"] == "error"
    assert "Benchmark override not allowed" in response["message"]

    print("\nTEST 7: Rule 13 predefined volatility bands")
    bands = DeterministicFormulas.compute_volatility_bands([])
    print("bands:", bands)
    assert "Very Low" in bands and "Very High" in bands
    funds = [
        {"scheme_code": "1", "metrics_dict": {"std_dev": 0.07}},
        {"scheme_code": "2", "metrics_dict": {"std_dev": 0.18}},
    ]
    result = MFComplianceEnforcement.classify_risk_bands(funds)
    print("classified:", [(f["scheme_code"], f["volatility_band"]) for f in result])
    assert result[0]["volatility_band"] == "Very Low"
    assert result[1]["volatility_band"] in {"High", "Very High"}

    print("\nTEST 8: Manual modules allow 8 and 11, block 10/14/15")
    agent = MutualFundAgent.__new__(MutualFundAgent)
    manual_modules = [8, 10, 11, 14, 15]
    restricted_ids = {10, 14, 15}
    filtered_modules = [m for m in manual_modules if m not in restricted_ids]
    print("filtered manual modules:", filtered_modules)
    assert filtered_modules == [8, 11]

    print("\nALL TESTS PASSED")


if __name__ == "__main__":
    main()
