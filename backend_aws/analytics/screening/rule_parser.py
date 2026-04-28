"""Rule parser for advanced screening."""

from typing import Any, Dict


SUPPORTED_OPERATORS = {">", "<", ">=", "<=", "=", "between"}


class RuleParser:
    @staticmethod
    def parse(rule: Dict[str, Any]) -> Dict[str, Any]:
        metric = str(rule.get("metric", "")).strip()
        operator = str(rule.get("operator", "")).strip().lower()

        if not metric:
            raise ValueError("Rule metric is required")
        if operator not in SUPPORTED_OPERATORS:
            raise ValueError(f"Unsupported operator: {operator}")

        parsed = {
            "metric": metric,
            "operator": operator,
            "value": rule.get("value"),
            "value_min": rule.get("value_min"),
            "value_max": rule.get("value_max"),
        }

        if operator == "between":
            low = parsed["value_min"] if parsed["value_min"] is not None else rule.get("min")
            high = parsed["value_max"] if parsed["value_max"] is not None else rule.get("max")
            if low is None or high is None:
                raw = rule.get("value")
                if isinstance(raw, (list, tuple)) and len(raw) == 2:
                    low, high = raw
            if low is None or high is None:
                raise ValueError("Between operator requires value_min and value_max")
            parsed["value_min"] = float(low)
            parsed["value_max"] = float(high)
        else:
            if parsed["value"] is None:
                raise ValueError(f"Operator {operator} requires a single value")
            parsed["value"] = float(parsed["value"])

        return parsed
