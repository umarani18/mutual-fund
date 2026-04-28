"""Query executor for advanced screening."""

from typing import Any, Dict, List, Optional

from analytics.screening.rule_parser import RuleParser
from analytics.screening.filter_engine import FilterEngine


class QueryExecutor:
    def __init__(self, amfi_service):
        self.amfi_service = amfi_service

    def execute(
        self,
        category: Optional[str],
        rules: List[Dict[str, Any]],
        limit: int,
        sort_by: Optional[str],
        sort_order: str,
        universe: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        base_universe = universe if universe is not None else (self.amfi_service.fetch_daily_nav() if self.amfi_service else [])
        initial_count = len(base_universe)

        if category:
            base_universe = [f for f in base_universe if str(f.get("category", "")).lower() == category.lower()]
        category_count = len(base_universe)

        parsed_rules = [RuleParser.parse(rule) for rule in (rules or [])]
        filtered = FilterEngine.apply_rules(base_universe, parsed_rules)

        if sort_by:
            filtered = FilterEngine.sort_funds(filtered, sort_by=sort_by, sort_order=sort_order)

        limited = filtered[: max(0, int(limit))]

        as_of = None
        if limited:
            as_of = max((x.get("nav_date") for x in limited if x.get("nav_date")), default=None)

        return {
            "status": "success",
            "count": len(limited),
            "total_matches": len(filtered),
            "funds": [
                {
                    "scheme_code": str(f.get("scheme_code")),
                    "scheme_name": f.get("scheme_name"),
                    "category": f.get("category"),
                    "nav": f.get("nav"),
                    "aum": f.get("aum"),
                    "expense_ratio": f.get("expense_ratio"),
                    "cagr": f.get("cagr"),
                    "sharpe": f.get("sharpe"),
                    "std_dev": f.get("std_dev"),
                    "max_drawdown": f.get("max_drawdown"),
                    "inception_date": f.get("inception_date"),
                    "fund_type": f.get("fund_type"),
                    "scheme_type": f.get("scheme_type"),
                    "plan_type": f.get("plan_type"),
                    "variant_type": f.get("variant_type"),
                    "risk_level": f.get("risk_level"),
                    "return_1y": f.get("return_1y"),
                    "return_3y": f.get("return_3y"),
                    "return_5y": f.get("return_5y"),
                    "return_10y": f.get("return_10y"),
                    "sortino": f.get("sortino"),
                    "alpha": f.get("alpha"),
                    "beta": f.get("beta"),
                    "downside_risk": f.get("downside_risk"),
                    "rolling_return_1y_avg": f.get("rolling_return_1y_avg"),
                    "nav_date": f.get("nav_date"),
                }
                for f in limited
            ],
            "applied_rules": parsed_rules,
            "observability": {
                "initial_universe_count": initial_count,
                "post_category_count": category_count,
                "post_rules_count": len(filtered),
                "returned_count": len(limited),
                "calculation_mode": "on_demand_screening",
                "sort_by": sort_by,
                "sort_order": sort_order,
                "cagr_period": "since_inception",
                "cagr_definition": "Annualized return computed over full available history (since inception), not 1Y/3Y/5Y point returns.",
                "as_of_date": as_of,
            },
        }
