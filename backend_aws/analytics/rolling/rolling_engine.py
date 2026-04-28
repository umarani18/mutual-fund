"""Rolling return analytics."""

from typing import Dict, List
import numpy as np


class RollingEngine:
    @staticmethod
    def calculate_rolling_returns(navs: List[float], window_days: int) -> List[float]:
        if not navs or len(navs) <= window_days or window_days <= 0:
            return []

        years = window_days / 252.0
        output: List[float] = []
        for i in range(window_days, len(navs)):
            start_nav = navs[i - window_days]
            end_nav = navs[i]
            if start_nav and start_nav > 0:
                output.append((end_nav / start_nav) ** (1.0 / years) - 1.0)
        return output

    @staticmethod
    def calculate_consistency_score(rolling_returns: List[float]) -> float:
        if not rolling_returns:
            return 0.0
        arr = np.array(rolling_returns)
        positive_ratio = float(np.mean(arr > 0))
        dispersion = float(np.std(arr))
        penalty = min(1.0, dispersion)
        return max(0.0, min(1.0, positive_ratio * (1.0 - penalty * 0.5)))

    @staticmethod
    def summarize(rolling_returns: List[float]) -> Dict[str, float]:
        if not rolling_returns:
            return {
                "mean_rolling_return": 0.0,
                "median_rolling_return": 0.0,
                "max_rolling_return": 0.0,
                "min_rolling_return": 0.0,
            }

        arr = np.array(rolling_returns)
        return {
            "mean_rolling_return": float(np.mean(arr)),
            "median_rolling_return": float(np.median(arr)),
            "max_rolling_return": float(np.max(arr)),
            "min_rolling_return": float(np.min(arr)),
        }
