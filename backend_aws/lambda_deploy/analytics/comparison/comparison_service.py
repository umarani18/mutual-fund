"""Fund comparison service for deterministic analytics."""

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from utils.deterministic_formulas import DeterministicFormulas


_PERIOD_MAP = {
    "1y": 1,
    "3y": 3,
    "5y": 5,
    "since_inception": None,
}


class ComparisonService:
    def __init__(self, amfi_service):
        self.amfi_service = amfi_service

    @staticmethod
    def _to_date(value: str):
        return datetime.strptime(value, "%Y-%m-%d").date()

    def _slice_by_period(self, series: List[Dict[str, Any]], period: str) -> List[Dict[str, Any]]:
        if not series:
            return []

        years = _PERIOD_MAP.get(str(period).lower(), 3)
        if years is None:
            return sorted(series, key=lambda x: x["nav_date"])

        ordered = sorted(series, key=lambda x: x["nav_date"])
        end_date = self._to_date(ordered[-1]["nav_date"])
        start_cutoff = end_date - timedelta(days=365 * years)
        sliced = [x for x in ordered if self._to_date(x["nav_date"]) >= start_cutoff]
        return sliced if len(sliced) > 1 else ordered

    @staticmethod
    def _daily_returns(navs: List[float]) -> List[float]:
        out: List[float] = []
        for i in range(1, len(navs)):
            prev = navs[i - 1]
            curr = navs[i]
            if prev and prev > 0:
                out.append((curr / prev) - 1.0)
        return out

    def _compute_metrics(self, scheme_code: str, series: List[Dict[str, Any]], metrics: List[str], rf_rate: float) -> Dict[str, Any]:
        navs = [float(s["nav_value"]) for s in series]
        returns = self._daily_returns(navs)
        result: Dict[str, Any] = {}

        master = self.amfi_service.get_fund_master(str(scheme_code)) or {}

        years = max(1e-6, len(navs) / 252.0)
        cagr = DeterministicFormulas.calculate_cagr(navs[0], navs[-1], years) if len(navs) >= 2 else 0.0
        std = DeterministicFormulas.calculate_standard_deviation(returns)
        sharpe = DeterministicFormulas.calculate_sharpe_ratio(cagr, rf_rate, std)
        max_drawdown = DeterministicFormulas.calculate_max_drawdown(navs)

        metric_map = {
            "cagr": cagr,
            "sharpe_ratio": sharpe,
            "standard_deviation": std,
            "expense_ratio": master.get("expense_ratio"),
            "aum": master.get("aum"),
            "max_drawdown": max_drawdown,
        }

        requested = metrics or list(metric_map.keys())
        for key in requested:
            norm = str(key).strip().lower().replace(" ", "_")
            if norm in metric_map:
                result[norm] = metric_map[norm]

        result["series_points"] = len(series)
        return result

    def compare_funds(
        self,
        fund_ids: List[str],
        period: str,
        metrics: Optional[List[str]] = None,
        benchmark_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        payloads: Dict[str, List[Dict[str, Any]]] = {}
        masters: Dict[str, Dict[str, Any]] = {}
        for fund_id in fund_ids:
            series = self.amfi_service.fetch_nav_timeseries(str(fund_id)) if self.amfi_service else []
            if not series:
                continue
            payloads[str(fund_id)] = self._slice_by_period(series, period)
            masters[str(fund_id)] = self.amfi_service.get_fund_master(str(fund_id)) or {}

        if not payloads:
            return {"status": "error", "message": "No data found for requested funds"}

        starts = [self._to_date(v[0]["nav_date"]) for v in payloads.values() if v]
        ends = [self._to_date(v[-1]["nav_date"]) for v in payloads.values() if v]
        aligned_start = max(starts)
        aligned_end = min(ends)

        aligned: Dict[str, List[Dict[str, Any]]] = {}
        for fund_id, series in payloads.items():
            trimmed = [
                x for x in series
                if aligned_start <= self._to_date(x["nav_date"]) <= aligned_end
            ]
            if len(trimmed) >= 2:
                aligned[fund_id] = trimmed

        rf_rate = float(getattr(self.amfi_service, "RISK_FREE_RATE", 0.0)) / 100.0
        comparison = {
            fund_id: self._compute_metrics(fund_id, series, metrics or [], rf_rate)
            for fund_id, series in aligned.items()
        }

        funds = []
        for fund_id, series in aligned.items():
            master = masters.get(fund_id, {})
            metric_row = comparison.get(fund_id, {})
            funds.append(
                {
                    "fund_master": {
                        "scheme_code": fund_id,
                        "scheme_name": master.get("scheme_name"),
                        "fund_house": master.get("amc_name"),
                        "category": master.get("category"),
                        "sub_category": master.get("fund_type") or master.get("scheme_type"),
                        "nav": master.get("nav"),
                        "nav_date": master.get("nav_date"),
                        "fund_manager": master.get("fund_manager"),
                        "benchmark": master.get("benchmark"),
                        "min_sip": master.get("min_sip"),
                        "risk_level": (master.get("risk_profile") or master.get("risk_level") or "Moderate").title(),
                        "expense_ratio": master.get("expense_ratio"),
                        "aum": master.get("aum"),
                        "aum_date": master.get("aum_date"),
                        "isin_growth": master.get("isin_growth"),
                        "isin_div_reinvest": master.get("isin_div_reinvest"),
                        "inception_date": master.get("inception_date"),
                    },
                    "fund_metrics": {
                        "cagr": metric_row.get("cagr"),
                        "sharpe": metric_row.get("sharpe_ratio") or master.get("sharpe"),
                        "std_dev": metric_row.get("standard_deviation") or master.get("std_dev"),
                        "max_drawdown": metric_row.get("max_drawdown") or master.get("max_drawdown"),
                        "expense_ratio": metric_row.get("expense_ratio") or master.get("expense_ratio"),
                        "aum": metric_row.get("aum") or master.get("aum"),
                        "return_1y": master.get("return_1y"),
                        "return_3y": master.get("return_3y"),
                        "return_5y": master.get("return_5y"),
                        "return_10y": master.get("return_10y"),
                        "alpha": master.get("alpha"),
                        "beta": master.get("beta"),
                        "portfolio_turnover": master.get("portfolio_turnover"),
                        "pe_ratio": master.get("pe_ratio"),
                        "pb_ratio": master.get("pb_ratio"),
                        "dividend_yield": master.get("dividend_yield"),
                    },
                    "nav_history": series,
                }
            )

        result = {
            "status": "success",
            "period": period,
            "aligned_start_date": aligned_start.isoformat(),
            "aligned_end_date": aligned_end.isoformat(),
            "comparison": comparison,
            "funds": funds,
            "observability": {
                "requested_funds": len(fund_ids),
                "funds_with_data": len(payloads),
                "funds_after_alignment": len(aligned),
                "calculation_window": period,
                "calculation_mode": "on_demand_comparison",
                "as_of_date": aligned_end.isoformat(),
            },
        }

        # Phase 1 placeholder; benchmark-specific output can be expanded in Phase 2.
        if benchmark_id:
            result["benchmark_id"] = str(benchmark_id)

        return result
