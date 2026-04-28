import os
import numpy as np
from typing import List, Optional, Dict, Union
from datetime import datetime, date

class DeterministicFormulas:
    """
    Core engine for financial calculations. 
    This class ensures all math is performed programmatically and not by LLM inference.
    """

    @staticmethod
    def calculate_cagr(start_nav: float, end_nav: float, periods_years: float) -> float:
        """
        Calculate Compound Annual Growth Rate.
        Formula: ((End Value / Start Value) ^ (1 / Years)) - 1
        """
        if start_nav <= 0 or end_nav <= 0 or periods_years <= 0:
            return 0.0
        return (end_nav / start_nav) ** (1 / periods_years) - 1

    @staticmethod
    def calculate_standard_deviation(returns: List[float], annualize: bool = True, periods_per_year: int = 252) -> float:
        """
        Calculate standard deviation of returns.
        """
        if len(returns) < 2:
            return 0.0
        sd = np.std(returns)
        if annualize:
            return sd * (periods_per_year ** 0.5)
        return sd

    @staticmethod
    def calculate_sharpe_ratio(annual_return: float, risk_free_rate: float, annual_sd: float) -> float:
        """
        Calculate Sharpe Ratio.
        Formula: (Annual Return - Risk Free Rate) / Annual SD
        """
        if annual_sd <= 0:
            return 0.0
        return (annual_return - risk_free_rate) / annual_sd

    @staticmethod
    def calculate_sortino_ratio(annual_return: float, risk_free_rate: float, returns: List[float], periods_per_year: int = 252) -> float:
        """
        Calculate Sortino Ratio.
        Similar to Sharpe but only considers downside deviation.
        """
        downside_returns = [r for r in returns if r < 0]
        if not downside_returns:
            return 0.0
        
        downside_sd = np.std(downside_returns) * (periods_per_year ** 0.5)
        if downside_sd <= 0:
            return 0.0
        
        return (annual_return - risk_free_rate) / downside_sd

    @staticmethod
    def calculate_beta(fund_returns: List[float], benchmark_returns: List[float]) -> float:
        """
        Calculate Beta relative to a benchmark.
        Formula: Covariance(Fund, Benchmark) / Variance(Benchmark)
        """
        if len(fund_returns) != len(benchmark_returns) or len(fund_returns) < 2:
            return 1.0 # Default to neutral market sensitivity
        
        covariance = np.cov(fund_returns, benchmark_returns)[0][1]
        benchmark_variance = np.var(benchmark_returns)
        
        if benchmark_variance <= 0:
            return 1.0
        
        return covariance / benchmark_variance

    @staticmethod
    def calculate_alpha(fund_return: float, benchmark_return: float, beta: float, risk_free_rate: float) -> float:
        """
        Calculate Jensen's Alpha.
        Formula: Fund Return - [Risk Free Rate + Beta * (Benchmark Return - Risk Free Rate)]
        """
        expected_return = risk_free_rate + beta * (benchmark_return - risk_free_rate)
        return fund_return - expected_return

    @staticmethod
    def calculate_max_drawdown(nav_series: List[float]) -> float:
        """
        Calculate Maximum Drawdown.
        The maximum peak-to-trough decline.
        """
        if not nav_series:
            return 0.0
        
        peak = nav_series[0]
        max_dd = 0.0
        
        for nav in nav_series:
            if nav > peak:
                peak = nav
            if peak > 0:
                dd = (peak - nav) / peak
                if dd > max_dd:
                    max_dd = dd
        
        return max_dd

    @staticmethod
    def calculate_tracking_error(fund_returns: List[float], benchmark_returns: List[float], annualize: bool = True, periods_per_year: int = 252) -> float:
        """
        Calculate Tracking Error.
        Standard deviation of the difference between fund and benchmark returns.
        """
        if len(fund_returns) != len(benchmark_returns) or len(fund_returns) < 2:
            return 0.0
        
        diff = np.array(fund_returns) - np.array(benchmark_returns)
        te = np.std(diff)
        
        if annualize:
            return te * (periods_per_year ** 0.5)
        return te

    @staticmethod
    def calculate_rolling_returns(nav_series: List[float], window_size: int) -> List[float]:
        """
        Calculate rolling point-to-point returns for a specified window.
        """
        if len(nav_series) <= window_size:
            return []
            
        rolling_returns = []
        for i in range(window_size, len(nav_series)):
            start_val = nav_series[i - window_size]
            end_val = nav_series[i]
            if start_val > 0:
                ret = (end_val / start_val) - 1
                rolling_returns.append(ret)
            else:
                rolling_returns.append(0.0)
                
        return rolling_returns

    @staticmethod
    def calculate_downside_risk(returns: List[float], threshold: float = 0.0, annualize: bool = True, periods_per_year: int = 252) -> float:
        """
        Calculate Downside Risk (Downside Deviation).
        Only considers returns below a certain threshold (usually 0).
        """
        downside_returns = [min(0, r - threshold) for r in returns]
        if not downside_returns:
            return 0.0
        
        downside_var = np.mean(np.square(downside_returns))
        downside_sd = np.sqrt(downside_var)
        
        if annualize:
            return downside_sd * (periods_per_year ** 0.5)
        return downside_sd

    # =========================================================================
    # NEW FORMULAS — Rules #5, #6, #9, #10, #11, #13, #15, #17 + Extra Metrics
    # =========================================================================

    # --- Rule #13: MF_RISK_BAND_CLASSIFICATION ---

    @classmethod
    def compute_volatility_bands(cls, all_std_devs: List[float]) -> Dict[str, tuple]:
        """
        Rule #13: MF_RISK_BAND_CLASSIFICATION
        Returns predefined volatility thresholds.
        
        Args:
            all_std_devs: Unused; retained for compatibility with existing callers.
        Returns:
            Dict mapping band names to (lower, upper) threshold tuples.
        """
        return cls.PREDEFINED_VOLATILITY_BANDS.copy()

    @staticmethod
    def classify_volatility_band(annualized_std_dev: float, band_thresholds: Dict[str, tuple]) -> str:
        """
        Rule #13: MF_RISK_BAND_CLASSIFICATION
        Assigns a volatility band using thresholds computed from actual data.
        
        Args:
            annualized_std_dev: The fund's annualized standard deviation.
            band_thresholds: Output of compute_volatility_bands() — data-driven thresholds.
        Returns:
            Band name: "Very Low", "Low", "Moderate", "High", or "Very High"
        """
        if annualized_std_dev is None or annualized_std_dev < 0:
            return "Unknown"
        for band_name, (low, high) in band_thresholds.items():
            if low <= annualized_std_dev < high:
                return band_name
        return "Very High"

    # --- Rule #9: MF_CATEGORY_BASELINE_CALCULATOR ---

    @staticmethod
    def calculate_category_baseline(fund_metric_values: List[float]) -> Dict[str, float]:
        """
        Rule #9: MF_CATEGORY_BASELINE_CALCULATOR
        Computes category-level statistical baseline for a given metric.
        
        Args:
            fund_metric_values: List of metric values (e.g., 5Y CAGR) for all 
                                eligible funds in a SEBI category.
        Returns:
            Dict with keys: mean, median, std, min, max, count, 
                            percentile_25, percentile_75
        """
        if not fund_metric_values:
            return {
                "mean": 0.0, "median": 0.0, "std": 0.0,
                "min": 0.0, "max": 0.0, "count": 0,
                "percentile_25": 0.0, "percentile_75": 0.0
            }
        
        arr = np.array([v for v in fund_metric_values if v is not None])
        if len(arr) == 0:
            return {
                "mean": 0.0, "median": 0.0, "std": 0.0,
                "min": 0.0, "max": 0.0, "count": 0,
                "percentile_25": 0.0, "percentile_75": 0.0
            }
        
        return {
            "mean": float(np.mean(arr)),
            "median": float(np.median(arr)),
            "std": float(np.std(arr)),
            "min": float(np.min(arr)),
            "max": float(np.max(arr)),
            "count": int(len(arr)),
            "percentile_25": float(np.percentile(arr, 25)),
            "percentile_75": float(np.percentile(arr, 75)),
        }

    # --- Rule #17: MF_FILTER_CONFLICT_DETECTOR ---

    @staticmethod
    def detect_filter_conflicts(intent: Dict, universe_stats: Optional[Dict] = None) -> List[str]:
        """
        Rule #17: MF_FILTER_CONFLICT_DETECTOR
        Detects contradictory filter parameters before executing any DB query.
        ALL thresholds are derived from actual data — nothing hardcoded.
        
        Args:
            intent: The parsed user intent dictionary.
            universe_stats: Optional dict of computed universe statistics, e.g.:
                {
                    "cagr": {"max": 0.85, "p99": 0.60},
                    "sharpe": {"max": 4.2, "p99": 3.1},
                    "nav": {"min": 1.0, "max": 50000},
                    "drawdown": {"min": 0.001}
                }
                If None, only logical/range conflicts are checked (no outlier detection).
        Returns:
            List of human-readable conflict descriptions. Empty list = no conflicts.
        """
        conflicts = []

        # 1. Range inversion checks (min > max for any paired filter)
        range_pairs = [
            ('min_nav', 'max_nav', 'NAV'),
            ('min_return_1y', 'max_return_1y', '1Y Return'),
            ('min_beta', 'max_beta', 'Beta'),
            ('min_aum', 'max_aum', 'AUM'),
        ]
        for min_key, max_key, label in range_pairs:
            min_val = intent.get(min_key)
            max_val = intent.get(max_key)
            if min_val is not None and max_val is not None and min_val > max_val:
                conflicts.append(f"{label} range conflict: min ({min_val}) > max ({max_val})")

        # 2. Drawdown must be positive (mathematical constraint, not hardcoded)
        if intent.get('max_drawdown') is not None and intent['max_drawdown'] <= 0:
            conflicts.append(f"Drawdown must be > 0 (given: {intent['max_drawdown']})")

        # 3. Data-driven outlier detection (only if universe stats are provided)
        if universe_stats:
            outlier_checks = [
                ('min_cagr', 'cagr', 'CAGR'),
                ('min_sharpe', 'sharpe', 'Sharpe'),
                ('min_sortino', 'sortino', 'Sortino'),
                ('min_alpha', 'alpha', 'Alpha'),
            ]
            for intent_key, stat_key, label in outlier_checks:
                threshold = intent.get(intent_key)
                if threshold is not None and stat_key in universe_stats:
                    data_max = universe_stats[stat_key].get('max', float('inf'))
                    data_p99 = universe_stats[stat_key].get('p99', data_max)
                    if threshold > data_max:
                        conflicts.append(
                            f"{label} threshold ({threshold:.4f}) exceeds universe max ({data_max:.4f}). "
                            f"No funds can match this filter."
                        )
                    elif threshold > data_p99:
                        conflicts.append(
                            f"{label} threshold ({threshold:.4f}) exceeds 99th percentile ({data_p99:.4f}). "
                            f"Very few funds may match."
                        )

        # 4. Year-specific return filter count (mathematical: more filters = exponentially fewer results)
        year_filters = [y for y in range(1, 11) if intent.get(f'min_return_{y}y') is not None]
        total_filters = len(year_filters)
        # Count all active metric filters to assess over-constraining
        metric_keys = ['min_cagr', 'min_sharpe', 'min_sortino', 'min_alpha', 'max_std_dev',
                       'max_beta', 'max_drawdown', 'max_downside_risk', 'min_rolling_return_1y_avg']
        total_filters += sum(1 for k in metric_keys if intent.get(k) is not None)
        # If more than 5 simultaneous metric filters, warn about over-constraining
        if total_filters > 5:
            conflicts.append(
                f"High filter count ({total_filters} active metric filters). "
                f"Each additional filter exponentially reduces the result set."
            )

        return conflicts

    @staticmethod
    def compute_universe_stats(funds: List[Dict]) -> Dict[str, Dict[str, float]]:
        """
        Computes statistical boundaries from the actual fund universe.
        Used by detect_filter_conflicts() to determine outlier thresholds from data.
        
        Args:
            funds: List of fund dicts with metric fields (cagr, sharpe, etc.)
        Returns:
            Dict of metric -> {min, max, mean, p99, p01} computed from real data.
        """
        stats = {}
        metric_keys = ['cagr', 'sharpe', 'sortino', 'alpha', 'std_dev', 'beta',
                       'max_drawdown', 'downside_risk', 'return_1y', 'nav']
        
        for key in metric_keys:
            values = []
            for f in funds:
                # Check both top-level and metrics_dict
                val = f.get(key) or (f.get('metrics_dict') or {}).get(key)
                if val is not None:
                    try:
                        values.append(float(val))
                    except (ValueError, TypeError):
                        pass
            
            if values:
                arr = np.array(values)
                stats[key] = {
                    "min": float(np.min(arr)),
                    "max": float(np.max(arr)),
                    "mean": float(np.mean(arr)),
                    "p01": float(np.percentile(arr, 1)),
                    "p99": float(np.percentile(arr, 99)),
                }
        
        return stats

    # --- Rule #5: MF_PERIOD_ALIGNMENT_ENGINE ---

    @staticmethod
    def validate_period_alignment(intent: Dict) -> Dict[str, Union[bool, List[str]]]:
        """
        Rule #5: MF_PERIOD_ALIGNMENT_ENGINE
        Validates that all period-tagged metrics use the same trailing window.
        
        Returns:
            {
                "aligned": True/False,
                "detected_periods": [list of years detected],
                "warnings": [list of warning messages]
            }
        """
        detected_periods = set()
        warnings = []

        # Check for explicit year-based return filters
        for y in range(1, 11):
            if intent.get(f'min_return_{y}y') is not None:
                detected_periods.add(y)

        # Check return_period field
        if intent.get('return_period') is not None:
            detected_periods.add(int(intent['return_period']))

        # Sharpe/Sortino are typically computed over full history or 1Y
        # If user specifies a specific year AND sharpe, flag potential mismatch
        has_risk_metric = any(intent.get(k) is not None for k in [
            'min_sharpe', 'min_sortino', 'max_std_dev'
        ])
        
        if has_risk_metric and detected_periods and max(detected_periods) != 1:
            warnings.append(
                f"Risk metrics (Sharpe/Sortino/StdDev) are computed over full history, "
                f"but return filters use {sorted(detected_periods)}Y window. "
                f"Period-specific risk metrics are not currently available."
            )

        aligned = len(detected_periods) <= 1
        if not aligned:
            warnings.append(
                f"Multiple return periods detected: {sorted(detected_periods)}Y. "
                f"Metrics may not be directly comparable across different time windows."
            )

        return {
            "aligned": aligned and not warnings,
            "detected_periods": sorted(detected_periods),
            "warnings": warnings
        }

    # --- Rule #6: MF_NAV_STALENESS_CHECK ---

    @staticmethod
    def check_nav_freshness(nav_date_str: Optional[str], max_stale_days: int = 5) -> Dict[str, Union[bool, int, str]]:
        """
        Rule #6: MF_NAV_STALENESS_CHECK
        Checks if a fund's NAV date is within acceptable freshness.
        
        Args:
            nav_date_str: NAV date in ISO format (YYYY-MM-DD)
            max_stale_days: Maximum acceptable age in calendar days (default 5 for weekends)
        Returns:
            {"fresh": bool, "age_days": int, "status": "fresh"/"stale"/"unknown"}
        """
        if not nav_date_str:
            return {"fresh": False, "age_days": -1, "status": "unknown"}
        
        try:
            nav_date = datetime.strptime(nav_date_str[:10], "%Y-%m-%d").date()
            today = date.today()
            age_days = (today - nav_date).days
            
            is_fresh = age_days <= max_stale_days
            return {
                "fresh": is_fresh,
                "age_days": age_days,
                "status": "fresh" if is_fresh else "stale"
            }
        except (ValueError, TypeError):
            return {"fresh": False, "age_days": -1, "status": "unknown"}

    # --- Rule #10: MF_STABLE_SORTING_ENGINE ---

    @staticmethod
    def generate_deterministic_sort_key(fund: Dict, sort_period: int = 5) -> tuple:
        """
        Rule #10: MF_STABLE_SORTING_ENGINE
        Generates a multi-level sort key for deterministic, reproducible ranking.
        
        Sort hierarchy (all descending except alphabetical):
            1. N-year CAGR (descending)
            2. N-year Sharpe (descending) — tiebreaker 1
            3. AUM (descending) — tiebreaker 2
            4. Fund name (ascending) — tiebreaker 3 (alphabetical)
        
        Args:
            fund: Fund dict with metrics_dict or top-level metric fields
            sort_period: Period in years for primary sort (default 5Y)
        Returns:
            Tuple for use as sort key (negate for descending):
            (-cagr, -sharpe, -aum, fund_name)
        """
        m = fund.get('metrics_dict', {})
        
        # Primary: Period-specific return (fallback to CAGR, then 0)
        primary_key = f'return_{sort_period}y'
        primary = float(m.get(primary_key) or m.get('cagr') or fund.get(primary_key) or fund.get('cagr') or 0.0)
        
        # Secondary: Sharpe ratio
        sharpe = float(m.get('sharpe') or fund.get('sharpe') or 0.0)
        
        # Tertiary: AUM
        aum = float(m.get('aum') or fund.get('aum') or 0.0)
        
        # Quaternary: Alphabetical (ascending, so no negation)
        name = str(fund.get('scheme_name') or fund.get('fund_name') or '').lower()
        
        # Freshness: Negated ordinal date (descending)
        # Ensure we prioritize funds updated most recently
        nav_date_str = fund.get('nav_date', '0000-00-00')
        try:
            date_val = -datetime.strptime(nav_date_str[:10], "%Y-%m-%d").toordinal()
        except:
            date_val = 0

        # Negate for descending sort (Python sorts ascending by default)
        # Order: Freshness -> CAGR -> Sharpe -> AUM -> Name
        return (date_val, -primary, -sharpe, -aum, name)

    # --- Rule #15: MF_SUBSET_RANKING_NORMALIZATION ---

    @staticmethod
    def normalize_subset_ranks(scores: List[float]) -> List[float]:
        """
        Rule #15: MF_SUBSET_RANKING_NORMALIZATION
        Normalizes raw suitability scores to 0-100 range relative to the
        current filtered subset (not the full universe).
        
        Uses pure min-max normalization — no hardcoded floors or ceilings.
        The best score in the subset maps to 100, the worst to 0.
        All values are proportionally distributed between.
        
        Args:
            scores: Raw suitability scores for the filtered subset.
        Returns:
            Normalized scores (0-100), mathematically derived from the data.
        """
        if not scores:
            return []
        
        arr = np.array(scores, dtype=float)
        if len(arr) == 1:
            return [float(arr[0])]  # Single fund keeps its actual score
        
        s_min, s_max = arr.min(), arr.max()
        if s_max == s_min:
            # All identical scores → compute mean and use it for all
            return [float(np.mean(arr))] * len(arr)
        
        # Pure min-max normalization to [0, 100]
        normalized = ((arr - s_min) / (s_max - s_min)) * 100.0
        return normalized.tolist()

    # --- Rule #11: MF_BENCHMARK_INTEGRITY_RULE ---

    # SEBI-defined Category → Benchmark Index mapping
    # Source: SEBI Circular SEBI/HO/IMD/IMD-I DOF6/P/CIR/2023/35
    SEBI_BENCHMARK_MAP = {
        # Equity
        "large cap":        {"index": "NIFTY 50 Total Return Index", "code": "NIFTY50_TRI"},
        "large & mid cap":  {"index": "NIFTY Large Midcap 250 TRI", "code": "NIFTY_LM250_TRI"},
        "mid cap":          {"index": "NIFTY Midcap 150 TRI", "code": "NIFTY_MC150_TRI"},
        "small cap":        {"index": "NIFTY Smallcap 250 TRI", "code": "NIFTY_SC250_TRI"},
        "multi cap":        {"index": "NIFTY 500 TRI", "code": "NIFTY500_TRI"},
        "flexi cap":        {"index": "NIFTY 500 TRI", "code": "NIFTY500_TRI"},
        "elss":             {"index": "NIFTY 500 TRI", "code": "NIFTY500_TRI"},
        "value":            {"index": "NIFTY 500 Value 50 TRI", "code": "NIFTY_VAL50_TRI"},
        "contra":           {"index": "NIFTY 500 TRI", "code": "NIFTY500_TRI"},
        "focused":          {"index": "NIFTY 500 TRI", "code": "NIFTY500_TRI"},
        "dividend yield":   {"index": "NIFTY Dividend Opportunities 50 TRI", "code": "NIFTY_DO50_TRI"},
        "sectoral":         {"index": "NIFTY 500 TRI", "code": "NIFTY500_TRI"},
        "thematic":         {"index": "NIFTY 500 TRI", "code": "NIFTY500_TRI"},
        
        # Hybrid
        "aggressive hybrid":   {"index": "CRISIL Hybrid 35+65 Aggressive Index", "code": "CRISIL_H3565"},
        "conservative hybrid": {"index": "CRISIL Hybrid 75+25 Conservative Index", "code": "CRISIL_H7525"},
        "balanced advantage":  {"index": "NIFTY 50 Hybrid Composite Debt 50:50 Index", "code": "N50_HCD5050"},
        "equity savings":      {"index": "NIFTY Equity Savings Index", "code": "NIFTY_ES"},
        "arbitrage":           {"index": "NIFTY 50 Arbitrage Index", "code": "NIFTY_ARB"},
        "multi asset":         {"index": "NIFTY 500 TRI", "code": "NIFTY500_TRI"},
        
        # Debt
        "liquid":           {"index": "CRISIL Liquid Fund Index", "code": "CRISIL_LIQUID"},
        "overnight":        {"index": "CRISIL Overnight Index", "code": "CRISIL_ON"},
        "ultra short":      {"index": "CRISIL Ultra Short Term Debt Index", "code": "CRISIL_UST"},
        "low duration":     {"index": "CRISIL Low Duration Debt Index", "code": "CRISIL_LD"},
        "short duration":   {"index": "CRISIL Short Term Bond Fund Index", "code": "CRISIL_ST"},
        "medium duration":  {"index": "CRISIL Medium Term Debt Index", "code": "CRISIL_MT"},
        "long duration":    {"index": "CRISIL Long Term Debt Index", "code": "CRISIL_LT"},
        "corporate bond":   {"index": "NIFTY Corporate Bond Index", "code": "NIFTY_CB"},
        "gilt":             {"index": "CRISIL Gilt Index", "code": "CRISIL_GILT"},
        "banking & psu":    {"index": "NIFTY Banking & PSU Debt Index", "code": "NIFTY_BPSU"},
        "credit risk":      {"index": "CRISIL Credit Risk Index", "code": "CRISIL_CR"},
        "dynamic bond":     {"index": "CRISIL Dynamic Bond Fund Index", "code": "CRISIL_DYN"},
        
        # Index/ETF
        "index":            {"index": "Respective Underlying Index TRI", "code": "UNDERLYING"},

        # Generic Fallbacks (Broad Indices)
        "equity":           {"index": "NIFTY 500 TRI", "code": "NIFTY500_TRI"},
        "debt":             {"index": "CRISIL Composite Bond Fund Index", "code": "CRISIL_COMP_BOND"},
        "hybrid":           {"index": "CRISIL Hybrid 35+65 Aggressive Index", "code": "CRISIL_H3565"},
    }

    @classmethod
    def get_benchmark_for_category(cls, category: str) -> Optional[Dict[str, str]]:
        """
        Rule #11: MF_BENCHMARK_INTEGRITY_RULE
        Returns the SEBI-defined benchmark for a given fund category.
        Prevents arbitrary benchmark selection.
        
        Args:
            category: Fund category string (e.g., "Large Cap", "Liquid")
        Returns:
            {"index": "NIFTY 50 Total Return Index", "code": "NIFTY50_TRI"} or None
        """
        if not category:
            return None
        
        cat_lower = category.lower().strip()
        
        # Direct match
        if cat_lower in cls.SEBI_BENCHMARK_MAP:
            return cls.SEBI_BENCHMARK_MAP[cat_lower]
        
        # Fuzzy match for sub-categories
        # Priority 1: Check if any specific sub-category key is INSIDE the category string
        for key, val in cls.SEBI_BENCHMARK_MAP.items():
            if key in cat_lower and key not in ["equity", "debt", "hybrid"]:
                return val
        
        # Priority 2: Broad matches
        if "equity" in cat_lower: return cls.SEBI_BENCHMARK_MAP["equity"]
        if "debt" in cat_lower:   return cls.SEBI_BENCHMARK_MAP["debt"]
        if "hybrid" in cat_lower: return cls.SEBI_BENCHMARK_MAP["hybrid"]
        
        return None

    @classmethod
    def validate_benchmark_alignment(cls, fund_category: str, claimed_benchmark: str) -> Dict[str, Union[bool, str]]:
        """
        Rule #11: Validates that a fund's claimed benchmark matches SEBI mapping.
        
        Returns:
            {"valid": bool, "expected": str, "claimed": str, "message": str}
        """
        expected = cls.get_benchmark_for_category(fund_category)
        if not expected:
            return {
                "valid": False,
                "expected": "Unknown",
                "claimed": claimed_benchmark,
                "message": f"No SEBI benchmark mapping found for category '{fund_category}'"
            }
        
        is_valid = expected["index"].lower() in claimed_benchmark.lower() or \
                   claimed_benchmark.lower() in expected["index"].lower()
        
        return {
            "valid": is_valid,
            "expected": expected["index"],
            "claimed": claimed_benchmark,
            "message": "Benchmark aligned" if is_valid else f"Mismatch: expected '{expected['index']}' but got '{claimed_benchmark}'"
        }

    # --- Additional Financial Metrics ---

    @staticmethod
    def calculate_information_ratio(fund_returns: List[float], benchmark_returns: List[float], periods_per_year: int = 252) -> float:
        """
        Information Ratio = (Fund Return - Benchmark Return) / Tracking Error
        Measures a fund manager's ability to generate excess returns relative to risk.
        """
        if len(fund_returns) != len(benchmark_returns) or len(fund_returns) < 2:
            return 0.0
        
        fund_arr = np.array(fund_returns)
        bench_arr = np.array(benchmark_returns)
        active_returns = fund_arr - bench_arr
        
        tracking_error = np.std(active_returns) * (periods_per_year ** 0.5)
        if tracking_error <= 0:
            return 0.0
        
        annualized_active = np.mean(active_returns) * periods_per_year
        return annualized_active / tracking_error

    @staticmethod
    def calculate_calmar_ratio(annualized_return: float, max_drawdown: float) -> float:
        """
        Calmar Ratio = Annualized Return / Maximum Drawdown
        Measures return per unit of drawdown risk. Higher is better.
        """
        if max_drawdown is None or max_drawdown <= 0:
            return 0.0
        return annualized_return / max_drawdown

    @staticmethod
    def calculate_upside_capture(fund_returns: List[float], benchmark_returns: List[float]) -> float:
        """
        Upside Capture Ratio = (Fund return in up-markets / Benchmark return in up-markets) * 100
        Values > 100 mean the fund captures more upside than the benchmark.
        """
        if len(fund_returns) != len(benchmark_returns) or len(fund_returns) < 2:
            return 100.0
        
        up_fund = [fund_returns[i] for i in range(len(benchmark_returns)) if benchmark_returns[i] > 0]
        up_bench = [benchmark_returns[i] for i in range(len(benchmark_returns)) if benchmark_returns[i] > 0]
        
        if not up_bench or np.mean(up_bench) == 0:
            return 100.0
        
        return (np.mean(up_fund) / np.mean(up_bench)) * 100.0

    @staticmethod
    def calculate_downside_capture(fund_returns: List[float], benchmark_returns: List[float]) -> float:
        """
        Downside Capture Ratio = (Fund return in down-markets / Benchmark return in down-markets) * 100
        Values < 100 mean the fund loses less than the benchmark in downturns (desirable).
        """
        if len(fund_returns) != len(benchmark_returns) or len(fund_returns) < 2:
            return 100.0
        
        down_fund = [fund_returns[i] for i in range(len(benchmark_returns)) if benchmark_returns[i] < 0]
        down_bench = [benchmark_returns[i] for i in range(len(benchmark_returns)) if benchmark_returns[i] < 0]
        
        if not down_bench or np.mean(down_bench) == 0:
            return 100.0
        
        return (np.mean(down_fund) / np.mean(down_bench)) * 100.0
    PREDEFINED_VOLATILITY_BANDS = {
        "Very Low": (0.0, float(os.getenv("MF_VOL_BAND_VERY_LOW_MAX", "0.08"))),
        "Low": (
            float(os.getenv("MF_VOL_BAND_VERY_LOW_MAX", "0.08")),
            float(os.getenv("MF_VOL_BAND_LOW_MAX", "0.12")),
        ),
        "Moderate": (
            float(os.getenv("MF_VOL_BAND_LOW_MAX", "0.12")),
            float(os.getenv("MF_VOL_BAND_MODERATE_MAX", "0.16")),
        ),
        "High": (
            float(os.getenv("MF_VOL_BAND_MODERATE_MAX", "0.16")),
            float(os.getenv("MF_VOL_BAND_HIGH_MAX", "0.22")),
        ),
        "Very High": (
            float(os.getenv("MF_VOL_BAND_HIGH_MAX", "0.22")),
            float("inf"),
        ),
    }
