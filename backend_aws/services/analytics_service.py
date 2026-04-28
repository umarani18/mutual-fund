"""Analytics service hub for deterministic module APIs."""

from typing import Any, Dict, List, Optional
import logging
from datetime import datetime

from analytics.benchmark.index_data_service import IndexDataService
from analytics.benchmark.outperformance_engine import OutperformanceEngine
from analytics.comparison.comparison_service import ComparisonService
from analytics.rolling.rolling_engine import RollingEngine
from analytics.screening.query_executor import QueryExecutor

logger = logging.getLogger(__name__)


class AnalyticsService:
    def __init__(self, amfi_service=None):
        self.amfi_service = amfi_service

    async def compare_funds(
        self,
        fund_ids: List[str],
        period: str = "3Y",
        metrics: Optional[List[str]] = None,
        benchmark_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not self.amfi_service:
            return {"status": "error", "message": "AMFI Service not initialized"}

        try:
            service = ComparisonService(self.amfi_service)
            return service.compare_funds(
                fund_ids=fund_ids,
                period=period,
                metrics=metrics,
                benchmark_id=benchmark_id,
            )
        except Exception as exc:
            logger.error("Error in compare_funds: %s", exc)
            return {"status": "error", "message": str(exc)}

    async def get_rolling_analysis(
        self,
        scheme_code: str,
        period_years: int = 3,
        period_months: Optional[int] = None,
        period_label: Optional[str] = None,
        frequency: str = "daily",
    ) -> Dict[str, Any]:
        if not self.amfi_service:
            return {"status": "error", "message": "AMFI Service not initialized"}

        try:
            def _resolve_period() -> Dict[str, Any]:
                # Prefer explicit label if provided by caller (e.g. 1M, 3Y)
                if period_label:
                    label = str(period_label).strip().upper()
                    if label.endswith("M") and label[:-1].isdigit():
                        months = max(1, int(label[:-1]))
                        return {"months": months, "years": None, "label": f"{months}M"}
                    if label.endswith("Y") and label[:-1].isdigit():
                        years = max(1, int(label[:-1]))
                        return {"months": years * 12, "years": years, "label": f"{years}Y"}

                # Fallback to explicit numeric months, then years
                if period_months is not None:
                    months = max(1, int(period_months))
                    return {"months": months, "years": None if months < 12 else months // 12, "label": f"{months}M"}

                years = max(1, int(period_years))
                return {"months": years * 12, "years": years, "label": f"{years}Y"}

            series = self.amfi_service.fetch_nav_timeseries(scheme_code)
            if not series:
                return {"status": "error", "message": "No data found for this scheme"}

            period = _resolve_period()
            ordered = sorted(series, key=lambda x: x["nav_date"])
            navs = [float(s["nav_value"]) for s in ordered]

            periods_per_year = 12 if str(frequency).lower() == "monthly" else 252
            sampling_step = max(1, 21) if periods_per_year == 12 else 1
            sampled_navs = navs[::sampling_step]

            months = period["months"]
            window = max(1, int(round((months / 12.0) * periods_per_year)))
            rolling_returns = RollingEngine.calculate_rolling_returns(sampled_navs, window_days=window)
            summary = RollingEngine.summarize(rolling_returns)
            consistency = RollingEngine.calculate_consistency_score(rolling_returns)

            return {
                "status": "success",
                "scheme_code": str(scheme_code),
                "period_years": period["years"],
                "period_months": months,
                "period_label": period["label"],
                "frequency": str(frequency).lower(),
                "rolling_returns": rolling_returns,
                "metrics": {
                    **summary,
                    "consistency_score": consistency,
                    "total_data_points": len(sampled_navs),
                    "rolling_windows_calculated": len(rolling_returns),
                },
                "observability": {
                    "calculation_mode": "on_demand_rolling",
                    "sampling_frequency": str(frequency).lower(),
                    "window_points": window,
                    "as_of_date": ordered[-1]["nav_date"] if ordered else None,
                },
            }
        except Exception as exc:
            logger.error("Error in get_rolling_analysis: %s", exc)
            return {"status": "error", "message": str(exc)}

    async def run_advanced_screen(
        self,
        category: Optional[str],
        rules: List[Dict[str, Any]],
        limit: int = 50,
        sort_by: Optional[str] = None,
        sort_order: str = "desc",
        universe: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        if not self.amfi_service:
            return {"status": "error", "message": "AMFI Service not initialized"}

        try:
            executor = QueryExecutor(self.amfi_service)
            return executor.execute(
                category=category,
                rules=rules,
                limit=limit,
                sort_by=sort_by,
                sort_order=sort_order,
                universe=universe,
            )
        except Exception as exc:
            logger.error("Error in run_advanced_screen: %s", exc)
            return {"status": "error", "message": str(exc)}

    async def get_benchmark_comparison(
        self,
        scheme_code: str,
        benchmark_id: Optional[str] = None,
        period: Optional[str] = None,
        frequency: str = "annual",
    ) -> Dict[str, Any]:
        if not self.amfi_service:
            return {"status": "error", "message": "AMFI Service not initialized"}

        try:
            series = self.amfi_service.fetch_nav_timeseries(scheme_code)
            if not series:
                return {"status": "error", "message": "No data found for this scheme"}

            master = self.amfi_service.get_fund_master(scheme_code) or {}
            category = master.get("category")

            from utils.deterministic_formulas import DeterministicFormulas

            benchmark_info = DeterministicFormulas.get_benchmark_for_category(category)
            if not benchmark_info:
                return {"status": "error", "message": f"No benchmark mapped for category: {category}"}
            if benchmark_id:
                requested = str(benchmark_id).strip().lower()
                mapped_code = str(benchmark_info.get("code") or "").strip().lower()
                mapped_name = str(benchmark_info.get("index") or "").strip().lower()
                if requested not in {mapped_code, mapped_name}:
                    return {
                        "status": "error",
                        "message": (
                            f"Benchmark override not allowed. "
                            f"Mapped benchmark for category '{category}' is '{benchmark_info.get('index')}'."
                        ),
                    }

            start_date = series[0]["nav_date"]
            end_date = series[-1]["nav_date"]
            bench_series = IndexDataService.get_benchmark_nav_series(benchmark_info["code"], start_date, end_date)
            if not bench_series:
                return {"status": "error", "message": "Unable to fetch benchmark series"}

            # Align fund and benchmark series by date
            fund_map = {s["nav_date"]: float(s["nav_value"]) for s in series}
            bench_map = {s["date"]: float(s["nav"]) for s in bench_series}
            
            common_dates = sorted(list(set(fund_map.keys()) & set(bench_map.keys())))
            
            if not common_dates:
                # If no exact overlap, try fuzzy alignment (similar to AmfiService)
                # But for on-demand UI, we prefer strict overlap if possible.
                # Fallback to simple trimming only if common_dates is empty.
                fund_navs = [float(s["nav_value"]) for s in series]
                bench_navs = [float(s["nav"]) for s in bench_series]
                min_len = min(len(fund_navs), len(bench_navs))
                fund_navs = fund_navs[-min_len:]
                bench_navs = bench_navs[-min_len:]
            else:
                fund_navs = [fund_map[d] for d in common_dates]
                bench_navs = [bench_map[d] for d in common_dates]

            if len(fund_navs) < 2:
                return {"status": "error", "message": "Insufficient data points for comparison after date alignment."}

            fund_returns = [
                (fund_navs[i] / fund_navs[i - 1] - 1)
                for i in range(1, len(fund_navs))
                if fund_navs[i - 1] > 0
            ]
            bench_returns = [
                (bench_navs[i] / bench_navs[i - 1] - 1)
                for i in range(1, len(bench_navs))
                if bench_navs[i - 1] > 0
            ]

            beta = OutperformanceEngine.calculate_beta(fund_returns, bench_returns)
            # Use real days between first and last common date for annualization
            days = (datetime.strptime(common_dates[-1], "%Y-%m-%d") - datetime.strptime(common_dates[0], "%Y-%m-%d")).days
            periods = (days / 365.25) if days > 0 else 0.0
            
            fund_ann = (pow(fund_navs[-1] / fund_navs[0], 1 / periods) - 1) if periods > 0 else 0.0
            bench_ann = (pow(bench_navs[-1] / bench_navs[0], 1 / periods) - 1) if periods > 0 else 0.0
            rf_rate = float(getattr(self.amfi_service, "RISK_FREE_RATE", 6.5)) / 100.0

            alpha = OutperformanceEngine.calculate_alpha(fund_ann, bench_ann, beta, rf_rate)
            excess = OutperformanceEngine.calculate_excess_return(fund_ann, bench_ann)
            frequency_ratio = OutperformanceEngine.calculate_outperformance_frequency(fund_returns, bench_returns)
            outperform_wins = sum(1 for i in range(len(fund_returns)) if fund_returns[i] > bench_returns[i])
            total_days = len(fund_returns)
            return {
                "status": "success",
                "scheme_code": str(scheme_code),
                "benchmark_name": benchmark_info.get("index"),
                "benchmark_code": benchmark_info.get("code"),
                "period": period,
                "frequency": frequency,
                "metrics": {
                    "alpha": alpha,
                    "beta": beta,
                    "excess_return": excess,
                    "outperform_wins": outperform_wins,
                    "total_days": total_days,
                    "outperformance_ratio": frequency_ratio,
                    "fund_annualized_return": fund_ann,
                    "benchmark_annualized_return": bench_ann,
                },
                "observability": {
                    "calculation_mode": "on_demand_benchmark",
                    "fund_points_used": len(fund_navs),
                    "benchmark_points_used": len(bench_navs),
                    "benchmark_data_source": bench_series[-1].get("source") if bench_series else None,
                    "as_of_date": end_date,
                },
            }
        except Exception as exc:
            logger.error("Error in get_benchmark_comparison: %s", exc)
            return {"status": "error", "message": str(exc)}
