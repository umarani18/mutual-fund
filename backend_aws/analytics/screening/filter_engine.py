"""Deterministic filter engine for fund screening."""

from typing import Any, Dict, List


_METRIC_ALIASES = {
    "aum": "aum",
    "expense_ratio": "expense_ratio",
    "fund_age": "fund_age",
    "cagr": "cagr",
    "sharpe": "sharpe",
    "std_dev": "std_dev",
    "max_drawdown": "max_drawdown",
}


class FilterEngine:
    @staticmethod
    def _normalize_metric_name(metric: str) -> str:
        key = metric.strip().lower().replace(" ", "_")
        return _METRIC_ALIASES.get(key, key)

    @staticmethod
    def _fund_age_years(fund: Dict[str, Any]) -> float:
        inception = fund.get("inception_date")
        if not inception:
            return 0.0
        try:
            year = int(str(inception)[:4])
        except Exception:
            return 0.0
        from datetime import date
        return max(0.0, float(date.today().year - year))

    @classmethod
    def _metric_value(cls, fund: Dict[str, Any], metric: str) -> float:
        norm = cls._normalize_metric_name(metric)
        if norm == "fund_age":
            return cls._fund_age_years(fund)
        value = fund.get(norm)
        if value is None:
            return float("nan")
        try:
            return float(value)
        except Exception:
            return float("nan")

    @classmethod
    def _match(cls, fund: Dict[str, Any], rule: Dict[str, Any]) -> bool:
        value = cls._metric_value(fund, rule["metric"])
        if value != value:  # NaN check
            return False

        op = rule["operator"]
        if op == ">":
            return value > rule["value"]
        if op == "<":
            return value < rule["value"]
        if op == ">=":
            return value >= rule["value"]
        if op == "<=":
            return value <= rule["value"]
        if op == "=":
            return value == rule["value"]
        if op == "between":
            return rule["value_min"] <= value <= rule["value_max"]
        return False

    @classmethod
    def apply_rules(cls, funds: List[Dict[str, Any]], parsed_rules: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        current = funds
        for rule in parsed_rules:
            current = [f for f in current if cls._match(f, rule)]
            if not current:
                break
        return current

    @classmethod
    def sort_funds(
        cls,
        funds: List[Dict[str, Any]],
        sort_by: str,
        sort_order: str,
    ) -> List[Dict[str, Any]]:
        if not sort_by:
            return funds

        reverse = str(sort_order).lower() == "desc"
        metric = cls._normalize_metric_name(sort_by)

        def key_fn(fund: Dict[str, Any]) -> float:
            try:
                return float(fund.get(metric) or 0.0)
            except Exception:
                return 0.0

        return sorted(funds, key=key_fn, reverse=reverse)
