import re
import os
from typing import List, Dict, Any, Optional
import numpy as np
import logging
from datetime import datetime, date, timedelta

from utils.deterministic_formulas import DeterministicFormulas

logger = logging.getLogger(__name__)


class MFComplianceEnforcement:
    """
    Implements Mutual Fund Compliance & Standardization Logic.
    
    MODULE REGISTRY — each module is opt-in via its integer ID:
    ┌──────┬──────────────────────────────────────────┬──────────────────────────────────────────────────┐
    │  ID  │  Rule Name                               │  What it does                                    │
    ├──────┼──────────────────────────────────────────┼──────────────────────────────────────────────────┤
    │   1  │  MF_ACTIVE_STATUS_VALIDATION             │  Exclude merged/wound-up/close-ended funds       │
    │   2  │  MF_CATEGORY_PURITY_ENFORCEMENT          │  Strict SEBI category purity (no mixing)         │
    │   3  │  MF_PLAN_STANDARDIZATION                 │  Isolate Direct/Regular and Growth/IDCW          │
    │   4  │  MF_HISTORY_CONSISTENCY_RULE             │  Ensure history >= requested return period       │
    │   5  │  MF_PERIOD_ALIGNMENT_ENGINE              │  Validate all metrics use same time window       │
    │   6  │  MF_NAV_STALENESS_CHECK                  │  Flag or exclude funds with outdated NAV         │
    │   7  │  MF_NULL_METRIC_EXCLUSION                │  Exclude funds with missing/NaN metrics          │
    │   8  │  MF_MIN_AUM_THRESHOLD_FILTER             │  Filter by minimum AUM (Assets Under Mgmt)      │
    │   9  │  MF_CATEGORY_BASELINE_CALCULATOR         │  Compare against category statistical baseline   │
    │  10  │  MF_STABLE_SORTING_ENGINE                │  Deterministic multi-level sorting               │
    │  11  │  MF_BENCHMARK_INTEGRITY_RULE             │  Enforce SEBI-mandated benchmark mapping        │
    │  12  │  MF_DRAWDOWN_FILTER_RULE                 │  Filter by maximum allowable drawdown            │
    │  13  │  MF_RISK_BAND_CLASSIFICATION             │  Assign data-driven volatility bands             │
    │  14  │  MF_SURVIVORSHIP_CONTROL                 │  Control for survivorship bias in averages       │
    │  15  │  MF_SUBSET_RANKING_NORMALIZATION         │  Normalize scores within filtered subset only    │
    │  16  │  MF_ADVISORY_INTENT_BLOCKER              │  Block or sanitize investment advice language    │
    │  17  │  MF_FILTER_CONFLICT_DETECTOR             │  Detect contradictory filter parameters early    │
    └──────┴──────────────────────────────────────────┴──────────────────────────────────────────────────┘

    Default enabled: [1, 4, 5, 7, 12, 16, 17] (Mandatory core rules)
    Pass the list of IDs you want in enabled_modules to apply_compliance_stack().
    Mandatory rules will always be executed regardless of input.
    """

    DISCLAIMER = "This tool is for Research and analytics purpose. Not advisory"

    # Prohibited words that trigger the advisory block (Educational Clarification)
    # We use plain strings here and build the regex boundary check dynamically for reliability.
    PROHIBITED_KEYWORDS = [
        "top", "best", "safe", "recommend", "recommends", "recommending", "recommendation",
        "suggest", "suggests", "suggesting", "suggested", "advisory", "advice", 
        "opinion", "guaranteed", "highly rated", "invest in", "buy", "which fund",
        "picks", "selection"
    ]

    # =========================================================================
    # Utility: Compliance Disclaimer & Text Sanitization
    # =========================================================================

    @classmethod
    def get_compliance_disclaimer(cls) -> str:
        """Returns the mandatory compliance header."""
        return f"**{cls.DISCLAIMER}**\n\n"

    @classmethod
    def detect_advisory_intent_blocking(cls, query: str) -> Optional[str]:
        """
        Strictly detects if the user query contains prohibited advisory-seeking language.
        If found, returns a specifically formatted educational clarification message.
        """
        query_low = query.lower()
        found_words = []
        
        # Robust word-boundary detection using regex
        for word in cls.PROHIBITED_KEYWORDS:
            pattern = rf"\b{re.escape(word)}\b"
            if re.search(pattern, query_low):
                found_words.append(word)

        if found_words:
            logger.info(f"🛡️ Advisory Intent Blocked. Found: {found_words}")
            
            # The message must be very clear that NO funds are being shown.
            blocked_msg = (
                f"I noticed you are looking for '{', '.join(found_words)}' funds. "
                "Please be aware that this is a **Research and Analytics-focused Educational Tool**, not an investment advisory platform. "
                "In compliance with regulations, we do not provide 'top', 'best', or 'recommended' lists as these are considered subjective advice. "
                "\n\n**No fund listing will be provided for this query.** "
                "\n\nTo see data, please use neutral terms like **'list'** or **'show'** along with objective filters (e.g., 'List Mid Cap funds with CAGR > 15%')."
            )
            return cls.get_compliance_disclaimer() + blocked_msg

        return None

    @classmethod
    def sanitize_text(cls, text: str) -> str:
        """
        Replaces advisory-style words with analytical/neutral alternatives.
        Ensures compliance with non-advisory regulations.
        """
        if not text:
            return ""

        sanitized = text
        replacements = {
            r"\btop\b":          "quantitatively ranked",
            r"\bbest\b":         "historically high-performing",
            r"\bsafe\b":         "low-volatility",
            r"\brecommended\b": "filtered",
            r"\brecommend\b":   "filter",
            r"\bsuggest\b":     "display",
            r"\bopinion\b":     "quantitative analysis",
            r"\badvice\b":      "data analysis",
            r"\badvisory\b":    "analytics",
        }
        for pattern, replacement in replacements.items():
            sanitized = re.sub(pattern, replacement, sanitized, flags=re.IGNORECASE)
        return sanitized

    # =========================================================================
    # MODULE 1: MF_ACTIVE_STATUS_VALIDATION
    # =========================================================================

    @staticmethod
    def _normalize_category_label(category: str) -> str:
        text = str(category or "").lower().strip()
        text = text.replace("&", " & ")
        text = re.sub(r"[^a-z0-9& ]+", " ", text)
        text = re.sub(r"\b(fund|funds|category|scheme|schemes)\b", " ", text)
        text = " ".join(text.split())
        return MFComplianceEnforcement.CATEGORY_ALIAS_MAP.get(text, text)

    @staticmethod
    def validate_active_status(funds: List[Dict]) -> List[Dict]:
        """
        Module 1: MF_ACTIVE_STATUS_VALIDATION
        Exclude merged, wound up, suspended, close-ended or zero-NAV schemes.
        """
        non_active_pattern = re.compile(
            r"merged|wound up|liquidated|suspended|terminated|closed", re.IGNORECASE
        )
        before = len(funds)
        result = []
        # Rule 1: Active if updated recently (e.g. within the last 7-10 days to account for weekends/holidays)
        today = date.today()
        active_cutoff_date = today - timedelta(days=7)
        active_cutoff = active_cutoff_date.isoformat() 
        
        for f in funds:
            name = f.get("scheme_name", "")
            nav = float(f.get("nav") or 0.0)
            scheme_type = f.get("scheme_type", "Open Ended")
            nav_date = f.get("nav_date", "")

            if nav <= 0:
                continue
            if scheme_type == "Close Ended" or "Close Ended" in name:
                continue
            if non_active_pattern.search(name):
                continue
            if not nav_date or nav_date < active_cutoff:
                continue
            result.append(f)

        logger.info(f"⚖️ Module 1 (Active Status): {before} → {len(result)} funds (Cutoff: {active_cutoff})")
        return result

    # =========================================================================
    # MODULE 2: MF_CATEGORY_PURITY_ENFORCEMENT
    # =========================================================================

    @staticmethod
    def enforce_category_purity(funds: List[Dict], target_category: str) -> List[Dict]:
        """
        Module 2: MF_CATEGORY_PURITY_ENFORCEMENT
        Strict equality check between scheme's SEBI category and target category.
        If target is 'any', returns all funds unchanged.
        """
        if not target_category or target_category.lower() == "any":
            return funds

        target_lower = MFComplianceEnforcement._normalize_category_label(target_category)
        before = len(funds)
        result = [
            f for f in funds
            if MFComplianceEnforcement._normalize_category_label(f.get("category", "")) == target_lower
        ]
        logger.info(f"⚖️ Module 2 (Category Purity '{target_category}'): {before} → {len(result)} funds")
        return result

    # =========================================================================
    # MODULE 3: MF_PLAN_STANDARDIZATION
    # =========================================================================

    @staticmethod
    def standardize_plans(
        funds: List[Dict],
        preferred_plan: str = "Direct",
        preferred_variant: str = "Growth"
    ) -> List[Dict]:
        """
        Module 3: MF_PLAN_STANDARDIZATION
        Isolate Direct/Regular and Growth/IDCW to prevent performance skew.
        Default is Direct Growth.
        """
        p_plan = "Direct" if "direct" in preferred_plan.lower() else "Regular"
        p_variant = "Growth" if "growth" in preferred_variant.lower() else "IDCW"

        before = len(funds)
        result = [
            f for f in funds
            if f.get("plan_type", "Regular") == p_plan
            and f.get("variant_type", "Growth") == p_variant
        ]
        logger.info(
            f"⚖️ Module 3 (Plan '{p_plan}/{p_variant}'): {before} → {len(result)} funds"
        )
        return result

    # =========================================================================
    # MODULE 4: MF_HISTORY_CONSISTENCY_RULE
    # =========================================================================

    @staticmethod
    def check_history_consistency(funds: List[Dict], target_year: Optional[int]) -> List[Dict]:
        """
        Module 4: MF_HISTORY_CONSISTENCY_RULE
        Excludes funds that do not have data for the requested performance period.
        """
        if not target_year:
            return funds
        
        db_key = f"return_{target_year}y"
        before = len(funds)
        result = []
        for fund in funds:
            inception_date = fund.get("inception_date") or fund.get("launch_date")
            nav_date = fund.get("nav_date")
            enough_history = False
            if inception_date:
                try:
                    start = datetime.strptime(str(inception_date)[:10], "%Y-%m-%d").date()
                    end = datetime.strptime(str(nav_date)[:10], "%Y-%m-%d").date() if nav_date else date.today()
                    enough_history = ((end - start).days / 365.25) >= target_year
                except (ValueError, TypeError):
                    enough_history = False
            if not enough_history and fund.get(db_key) is not None:
                enough_history = True
            if enough_history:
                result.append(fund)
        logger.info(f"⚖️ Module 4 (History Consistency '{target_year}Y'): {before} → {len(result)} funds")
        return result

    # =========================================================================
    # MODULE 7: MF_NULL_METRIC_EXCLUSION
    # =========================================================================

    @staticmethod
    def exclude_null_metrics(funds: List[Dict], intent: Dict[str, Any]) -> List[Dict]:
        """
        Module 7: MF_NULL_METRIC_EXCLUSION
        Excludes funds where requested metrics are missing (NaN or None).
        """
        metric_keys = []
        for y in range(1, 11):
            if intent.get(f'min_return_{y}y') is not None:
                metric_keys.append(f"return_{y}y")
        
        if intent.get('min_cagr'): metric_keys.append('cagr')
        if intent.get('min_sharpe'): metric_keys.append('sharpe')
        
        if not metric_keys:
            return funds
            
        before = len(funds)
        result = []
        for f in funds:
            is_valid = True
            for k in metric_keys:
                if f.get(k) is None:
                    is_valid = False
                    break
            if is_valid:
                result.append(f)
                
        logger.info(f"⚖️ Module 7 (Null Exclusion): {before} → {len(result)} funds (Checked: {metric_keys})")
        return result

    # =========================================================================
    # MODULE 8: MF_MIN_AUM_THRESHOLD_FILTER
    # =========================================================================

    @staticmethod
    def filter_by_aum(funds: List[Dict], min_aum: Optional[float], max_aum: Optional[float]) -> List[Dict]:
        """
        Module 8: MF_MIN_AUM_THRESHOLD_FILTER
        Filter funds by AUM in Crores.
        """
        if min_aum is None and max_aum is None:
            return funds
            
        before = len(funds)
        result = []
        for f in funds:
            try:
                aum = float(f.get("aum") or 0.0)
                if min_aum is not None and aum < min_aum:
                    continue
                if max_aum is not None and aum > max_aum:
                    continue
                result.append(f)
            except (ValueError, TypeError):
                continue
            
        logger.info(f"⚖️ Module 8 (AUM Filter {min_aum}-{max_aum}): {before} → {len(result)} funds")
        return result

    # =========================================================================
    # MODULE 5: MF_PERIOD_ALIGNMENT_ENGINE
    # =========================================================================

    @classmethod
    def validate_period_alignment(cls, intent: Dict[str, Any]) -> Dict[str, Any]:
        """
        Module 5: MF_PERIOD_ALIGNMENT_ENGINE
        Validates that all period-specific metric filters in the intent refer to the
        same trailing window. Wraps DeterministicFormulas.validate_period_alignment().

        Returns:
            {"aligned": bool, "detected_periods": [...], "warnings": [...]}
        """
        result = DeterministicFormulas.validate_period_alignment(intent)
        if result.get("warnings"):
            for w in result["warnings"]:
                logger.warning(f"⚖️ Module 5 (Period Alignment): {w}")
        return result

    # =========================================================================
    # MODULE 6: MF_NAV_STALENESS_CHECK
    # =========================================================================

    @classmethod
    def flag_stale_nav_funds(cls, funds: List[Dict], max_stale_days: int = 5) -> List[Dict]:
        """
        Module 6: MF_NAV_STALENESS_CHECK (per-fund)
        Attaches 'nav_stale' (bool) and 'nav_age_days' (int) fields to each fund.
        Funds are NOT excluded — only flagged so the UI can display a staleness badge.

        Args:
            funds: List of fund dicts that must contain a 'nav_date' field.
            max_stale_days: Maximum acceptable NAV age in calendar days (default 5).
        Returns:
            Same list with 'nav_stale', 'nav_age_days', 'nav_freshness_status' attached.
        """
        for f in funds:
            result = DeterministicFormulas.check_nav_freshness(
                f.get("nav_date"), max_stale_days=max_stale_days
            )
            f["nav_stale"] = not result["fresh"]
            f["nav_age_days"] = result["age_days"]
            f["nav_freshness_status"] = result["status"]

        stale_count = sum(1 for f in funds if f.get("nav_stale"))
        if stale_count:
            logger.warning(
                f"⚖️ Module 6 (NAV Staleness): {stale_count}/{len(funds)} funds have stale NAV (>{max_stale_days}d)"
            )
        return funds

    # =========================================================================
    # MODULE 9: MF_CATEGORY_BASELINE_CALCULATOR
    # =========================================================================

    @classmethod
    def attach_category_baseline(
        cls,
        funds: List[Dict],
        primary_metric: str = "return_5y"
    ) -> List[Dict]:
        """
        Module 9: MF_CATEGORY_BASELINE_CALCULATOR
        Computes category-level statistical baseline for the primary metric
        across the filtered candidate set, then attaches:
            - metrics_dict['category_baseline_mean']
            - metrics_dict['vs_category_avg']
        to every fund dict.

        Args:
            funds: Funds with 'metrics_dict' populated.
            primary_metric: Key to compute baseline for (default 'return_5y').
        Returns:
            Same list with baseline stats attached per fund.
        """
        # Baseline for Primary Metric
        weighting_method = str(os.getenv("MF_CATEGORY_BASELINE_WEIGHTING", "equal")).lower()
        eligible = []
        for fund in funds:
            metrics = fund.get("metrics_dict", {})
            metric_value = metrics.get(primary_metric)
            if metric_value is None:
                metric_value = metrics.get("cagr")
            if metric_value is None:
                continue
            weight = float(fund.get("aum") or metrics.get("aum") or 1.0)
            eligible.append((float(metric_value), max(weight, 0.0)))

        values = [value for value, _ in eligible]
        baseline = DeterministicFormulas.calculate_category_baseline(values)
        if eligible and weighting_method == "aum":
            total_weight = sum(weight for _, weight in eligible)
            if total_weight > 0:
                baseline["mean"] = float(sum(value * weight for value, weight in eligible) / total_weight)
        
        # Baseline for Essentials (Expense Ratio, Turnover)
        expense_vals = [float(f.get("expense_ratio") or f.get("metrics_dict", {}).get("expense_ratio") or 0.0) 
                        for f in funds if (f.get("expense_ratio") or f.get("metrics_dict", {}).get("expense_ratio")) is not None]
        turnover_vals = [float(f.get("portfolio_turnover") or f.get("metrics_dict", {}).get("portfolio_turnover") or 0.0) 
                         for f in funds if (f.get("portfolio_turnover") or f.get("metrics_dict", {}).get("portfolio_turnover")) is not None]
        
        if weighting_method == "aum":
            expense_pairs = [
                (
                    float(f.get("expense_ratio") or f.get("metrics_dict", {}).get("expense_ratio")),
                    float(f.get("aum") or f.get("metrics_dict", {}).get("aum") or 1.0),
                )
                for f in funds
                if (f.get("expense_ratio") or f.get("metrics_dict", {}).get("expense_ratio")) is not None
            ]
            turnover_pairs = [
                (
                    float(f.get("portfolio_turnover") or f.get("metrics_dict", {}).get("portfolio_turnover")),
                    float(f.get("aum") or f.get("metrics_dict", {}).get("aum") or 1.0),
                )
                for f in funds
                if (f.get("portfolio_turnover") or f.get("metrics_dict", {}).get("portfolio_turnover")) is not None
            ]
            ex_avg = float(sum(v * w for v, w in expense_pairs) / sum(w for _, w in expense_pairs)) if expense_pairs else None
            tr_avg = float(sum(v * w for v, w in turnover_pairs) / sum(w for _, w in turnover_pairs)) if turnover_pairs else None
        else:
            ex_avg = float(np.mean(expense_vals)) if expense_vals else None
            tr_avg = float(np.mean(turnover_vals)) if turnover_vals else None

        logger.info(
            f"⚖️ Module 9 (Category Baseline '{primary_metric}'): "
            f"mean={baseline['mean']:.2%}, expense_avg={ex_avg}, turnover_avg={tr_avg}, "
            f"n={baseline['count']}, weighting={weighting_method}"
        )
        
        mean_val = baseline.get("mean", 0.0)
        for f in funds:
            m = f.setdefault("metrics_dict", {})
            fund_val = float(m.get(primary_metric) or m.get("cagr") or 0.0)
            m["category_baseline_mean"] = mean_val
            m["vs_category_avg"] = fund_val - mean_val if mean_val != 0.0 else None
            m["category_expense_ratio_avg"] = ex_avg
            m["category_turnover_avg"] = tr_avg
        return funds

    # =========================================================================
    # MODULE 10: MF_STABLE_SORTING_ENGINE
    # =========================================================================

    @classmethod
    def apply_stable_sort(cls, funds: List[Dict], sort_period: int = 5) -> List[Dict]:
        """
        Module 10: MF_STABLE_SORTING_ENGINE
        Applies deterministic multi-level sort using DeterministicFormulas.

        Sort hierarchy (all descending except name which is ascending):
            1. N-year CAGR/return  (primary)
            2. Sharpe ratio        (tiebreaker 1)
            3. AUM                 (tiebreaker 2)
            4. Fund name A→Z       (tiebreaker 3, fully deterministic)

        Args:
            funds: List of fund dicts with 'metrics_dict' populated.
            sort_period: Number of years to use as primary sort key (default 5).
        Returns:
            Sorted list (best first).
        """
        funds.sort(
            key=lambda x: DeterministicFormulas.generate_deterministic_sort_key(x, sort_period)
        )
        logger.info(f"⚖️ Module 10 (Stable Sort): sorted {len(funds)} funds by {sort_period}Y CAGR → Sharpe → AUM → Name")
        return funds

    # =========================================================================
    # MODULE 12: MF_DRAWDOWN_FILTER_RULE
    # =========================================================================

    @staticmethod
    def filter_by_drawdown(funds: List[Dict], max_drawdown: Optional[float]) -> List[Dict]:
        """
        Module 12: MF_DRAWDOWN_FILTER_RULE
        Apply deterministic drawdown filter.
        """
        if max_drawdown is None:
            return funds
            
        before = len(funds)
        result = [f for f in funds if float(f.get('max_drawdown') or 1.0) <= max_drawdown]
        logger.info(f"⚖️ Module 12 (Drawdown < {max_drawdown:.2%}): {before} → {len(result)} funds")
        return result

    # =========================================================================
    # MODULE 11: MF_BENCHMARK_INTEGRITY_RULE
    # =========================================================================

    @classmethod
    def attach_sebi_benchmark(cls, funds: List[Dict]) -> List[Dict]:
        """
        Module 11: MF_BENCHMARK_INTEGRITY_RULE
        Attaches the SEBI-mandated benchmark index name and code to each fund
        based on its category. Prevents arbitrary benchmark comparisons.

        Adds to each fund dict:
            - 'sebi_benchmark': {"index": "...", "code": "..."}  or None
        Returns:
            Same list with benchmark info attached.
        """
        unresolved = 0
        for f in funds:
            category = f.get("category", "")
            benchmark = DeterministicFormulas.get_benchmark_for_category(category)
            f["sebi_benchmark"] = benchmark
            if not benchmark:
                unresolved += 1
        logger.info(
            f"⚖️ Module 11 (Benchmark Integrity): attached benchmarks to {len(funds) - unresolved}/{len(funds)} funds"
        )
        return funds

    # =========================================================================
    # MODULE 13: MF_RISK_BAND_CLASSIFICATION
    # =========================================================================

    @classmethod
    def classify_risk_bands(cls, funds: List[Dict]) -> List[Dict]:
        """
        Module 13: MF_RISK_BAND_CLASSIFICATION
        Applies predefined volatility band thresholds and tags each fund.

        Adds to each fund dict:
            - 'volatility_band': "Very Low" | "Low" | "Moderate" | "High" | "Very High"
        Returns:
            Same list with 'volatility_band' attached.
        """
        band_thresholds = DeterministicFormulas.compute_volatility_bands([])

        for f in funds:
            sd = float(f.get("metrics_dict", {}).get("std_dev") or f.get("std_dev") or 0.0)
            f["volatility_band"] = DeterministicFormulas.classify_volatility_band(sd, band_thresholds)

        logger.info(
            f"⚖️ Module 13 (Risk Bands): classified {len(funds)} funds "
            f"using thresholds {', '.join(f'{k}:[{v[0]:.3f},{v[1]:.3f})' for k, v in band_thresholds.items() if v[1] != float('inf'))}"
        )
        return funds

    # =========================================================================
    # MODULE 14: MF_SURVIVORSHIP_CONTROL
    # =========================================================================

    @staticmethod
    def control_survivorship_bias(funds: List[Dict]) -> List[Dict]:
        """
        Module 14: MF_SURVIVORSHIP_CONTROL (Placeholder)
        Ensure historical averages are not biased.
        """
        return funds

    # =========================================================================
    # MODULE 15: MF_SUBSET_RANKING_NORMALIZATION
    # =========================================================================

    @classmethod
    def normalize_suitability_scores(cls, funds: List[Dict], score_key: str = "suitability_score") -> List[Dict]:
        """
        Module 15: MF_SUBSET_RANKING_NORMALIZATION
        Min-max normalizes suitability scores to 0-100 relative to only this
        filtered subset, not the global fund universe.

        Reads fund[score_key] and writes back the normalized value.
        Returns:
            Same list with updated suitability scores.
        """
        raw_scores = [float(f.get(score_key) or 0.0) for f in funds]
        normalized = DeterministicFormulas.normalize_subset_ranks(raw_scores)
        for f, ns in zip(funds, normalized):
            f[score_key] = ns
        logger.info(
            f"⚖️ Module 15 (Score Normalization): normalized {len(funds)} scores "
            f"range [{min(normalized):.1f}, {max(normalized):.1f}]" if normalized else
            f"⚖️ Module 15 (Score Normalization): no scores to normalize"
        )
        return funds

    # =========================================================================
    # MODULE 16: MF_ADVISORY_INTENT_BLOCKER
    # =========================================================================

    @classmethod
    def block_advisory_intent(cls, funds: List[Dict]) -> List[Dict]:
        """
        Module 16: MF_ADVISORY_INTENT_BLOCKER
        Ensures consistency of non-advisory tone within processing.
        (Primarily a textual sanitization flag in this stack)
        """
        # Sanitization logic is globally available via cls.sanitize_text
        logger.info(f"⚖️ Module 16 (Advisory Blocker): Applied text sanitization protocols.")
        return funds

    # =========================================================================
    # MODULE 17: MF_FILTER_CONFLICT_DETECTOR
    # =========================================================================

    @classmethod
    def detect_filter_conflicts(
        cls,
        intent: Dict[str, Any],
        universe_stats: Optional[Dict] = None
    ) -> List[str]:
        """
        Module 17: MF_FILTER_CONFLICT_DETECTOR
        Detects contradictory filter parameters BEFORE executing any DB query.
        All thresholds are derived from actual data — nothing hardcoded.

        Args:
            intent: The parsed user intent dictionary.
            universe_stats: Optional dict of computed universe statistics.
                            Produced by DeterministicFormulas.compute_universe_stats().
        Returns:
            List of human-readable conflict descriptions. Empty list = no conflicts.
        """
        conflicts = DeterministicFormulas.detect_filter_conflicts(intent, universe_stats)
        if conflicts:
            for c in conflicts:
                logger.warning(f"⚖️ Module 17 (Filter Conflict): {c}")
        return conflicts

    # =========================================================================
    # MAIN ENTRY POINT: apply_compliance_stack
    # =========================================================================

    @classmethod
    def apply_compliance_stack(
        cls,
        funds: List[Dict],
        intent: Dict[str, Any],
        enabled_modules: Optional[List[int]] = None,
        sort_period: int = 5,
        nav_max_stale_days: int = 5,
        force_mandatory: bool = True
    ) -> List[Dict]:
        """
        Unified compliance stack. Applies ONLY the selected modules in order.

        Args:
            funds:              Candidate fund list produced by NumPy filtering.
            intent:             Parsed user intent dictionary.
            enabled_modules:    List of module IDs to activate.
                                Note: 1, 4, 5, 7, 12, 16, 17 are always executed.
                                Default set: [1, 4, 5, 7, 12, 16, 17]
                                Full set: [1-17]
            sort_period:        Sort period for Module 10 (years, default 5).
            nav_max_stale_days: Staleness threshold for Module 6 (days, default 5).

        Module Execution Order (when all enabled):
            17 → pre-filter conflict check  (returns conflicts, does not filter)
            1  → active status filter       (removes funds)
            2  → category purity filter     (removes funds)
            3  → plan standardization       (removes funds)
            5  → period alignment check     (attaches warnings, does not filter)
            6  → NAV staleness flagging     (attaches flags, does not remove)
            9  → category baseline stats    (attaches stats to metrics_dict)
            10 → stable deterministic sort  (reorders)
            11 → SEBI benchmark attachment  (attaches benchmark field)
            13 → volatility band tagging    (attaches band field)
            15 → score normalization        (normalizes suitability_score)

        Returns:
            Processed fund list (may be smaller than input if filters ran).
            Extra context fields are attached directly to fund dicts.
        """
        if not funds:
            return []

        m_set = {1, 4, 10, 5, 7, 12, 16, 17}
        if enabled_modules is None:
            enabled_modules = list(m_set)
        elif force_mandatory:
            # Force mandatory modules into the execution set
            enabled_modules = list(set(enabled_modules) | m_set)

        logger.info(f"⚖️ Compliance Stack starting with {len(funds)} funds. Active modules: {enabled_modules}")

        # ── Module 17: Pre-filter conflict check (runs first, does NOT filter funds) ──
        if 17 in enabled_modules:
            conflicts = cls.detect_filter_conflicts(intent)
            # Attach conflict warnings to the first fund's context for upstream use
            # (The agent checks for conflicts before calling this stack, so this is
            #  a secondary safety net. Conflicts here are non-blocking.)
            if conflicts:
                logger.warning(f"⚖️ Module 17: {len(conflicts)} conflict(s) detected inside stack (non-blocking at this stage).")

        # ── Module 1: Active Status Validation (removes funds) ──
        if 1 in enabled_modules:
            funds = cls.validate_active_status(funds)
            if not funds:
                logger.warning("⚖️ Module 1: All funds eliminated by active status filter.")
                return []

        # ── Module 2: Category Purity (removes funds) ──
        if 2 in enabled_modules:
            target_cat = intent.get("fundtype", "any")
            funds = cls.enforce_category_purity(funds, target_cat)
            if not funds:
                logger.warning("⚖️ Module 2: All funds eliminated by category purity filter.")
                return []

        # ── Module 3: Plan Standardization (removes funds) ──
        if 3 in enabled_modules:
            pref_plan = intent.get("plan_type", "Direct")
            pref_variant = intent.get("variant_type", "Growth")
            funds = cls.standardize_plans(funds, pref_plan, pref_variant)
            if not funds:
                logger.warning("⚖️ Module 3: All funds eliminated by plan standardization filter.")
                return []

        # ── Module 4: History Consistency (removes funds) ──
        if 4 in enabled_modules:
            # Detect target year from intent or prompt
            target_year = None
            for y in range(1, 11):
                if intent.get(f'min_return_{y}y') is not None or f'{y}y' in str(intent.get('raw_query', '')).lower() or f'{y} year' in str(intent.get('raw_query', '')).lower():
                    target_year = y
                    break
            funds = cls.check_history_consistency(funds, target_year)
            if not funds:
                logger.warning(f"⚖️ Module 4: All funds eliminated by history consistency ({target_year}Y).")
                return []

        # ── Module 7: Null Metric Exclusion (removes funds) ──
        if 7 in enabled_modules:
            funds = cls.exclude_null_metrics(funds, intent)
            if not funds:
                logger.warning("⚖️ Module 7: All funds eliminated by null metric exclusion.")
                return []

        # ── Module 8: AUM Filter (removes funds) ──
        if 8 in enabled_modules:
            min_aum = intent.get("min_aum")
            max_aum = intent.get("max_aum")
            funds = cls.filter_by_aum(funds, min_aum, max_aum)
            if not funds:
                logger.warning("⚖️ Module 8: All funds eliminated by AUM filter.")
                return []

        # ── Module 5: Period Alignment (attaches warnings, does NOT filter) ──
        if 5 in enabled_modules:
            alignment = cls.validate_period_alignment(intent)
            # Attach alignment result to each fund for downstream reference
            for f in funds:
                f["period_alignment"] = alignment

        # ── Module 6: NAV Staleness Flagging (attaches fields, does NOT remove) ──
        if 6 in enabled_modules:
            funds = cls.flag_stale_nav_funds(funds, max_stale_days=nav_max_stale_days)
            exclude_stale = intent.get("exclude_stale_nav", True)
            if exclude_stale:
                before = len(funds)
                funds = [f for f in funds if not f.get("nav_stale")]
                logger.info(f"⚖️ Module 6 (Exclude Stale NAV): {before} → {len(funds)} funds")
                if not funds:
                    logger.warning("⚠️ Module 6: All funds eliminated by NAV freshness filter.")
                    return []

        # ── Module 9: Category Baseline Calculator (attaches to metrics_dict) ──
        if 9 in enabled_modules:
            # Determine the primary metric from intent
            sort_y = intent.get("return_period") or sort_period
            for y in range(10, 0, -1):
                if intent.get(f"min_return_{y}y") is not None:
                    sort_y = y
                    break
            primary_metric = f"return_{sort_y}y"
            funds = cls.attach_category_baseline(funds, primary_metric=primary_metric)

        # ── Module 12: Drawdown Filter (removes funds) ──
        if 12 in enabled_modules:
            max_dd = intent.get("max_drawdown")
            funds = cls.filter_by_drawdown(funds, max_dd)
            if not funds:
                logger.warning(f"⚖️ Module 12: All funds eliminated by drawdown filter.")
                return []

        # ── Module 10: Stable Sorting Engine (reorders list) ──
        if 10 in enabled_modules:
            # Determine sort period from intent (highest specific year filter wins)
            sp = int(intent.get("return_period") or sort_period)
            for y in range(10, 0, -1):
                if intent.get(f"min_return_{y}y") is not None:
                    sp = y
                    break
            funds = cls.apply_stable_sort(funds, sort_period=sp)

        # ── Module 11: SEBI Benchmark Integrity (attaches benchmark field) ──
        if 11 in enabled_modules:
            funds = cls.attach_sebi_benchmark(funds)

        # ── Module 13: Risk Band Classification (attaches volatility_band) ──
        if 13 in enabled_modules:
            funds = cls.classify_risk_bands(funds)

        # ── Module 15: Subset Ranking Normalization (normalizes suitability_score) ──
        if 15 in enabled_modules:
            funds = cls.normalize_suitability_scores(funds)

        # ── Module 16: Advisory Intent Blocker (enrichment phase) ──
        if 16 in enabled_modules:
            funds = cls.block_advisory_intent(funds)

        # ── Module 14: Survivorship Control (enrichment phase) ──
        if 14 in enabled_modules:
            funds = cls.control_survivorship_bias(funds)

        logger.info(f"⚖️ Compliance Stack complete. Output: {len(funds)} funds.")
        return funds
    CATEGORY_ALIAS_MAP = {
        "largecap": "large cap",
        "large cap": "large cap",
        "midcap": "mid cap",
        "mid cap": "mid cap",
        "smallcap": "small cap",
        "small cap": "small cap",
        "large and mid cap": "large & mid cap",
        "large & mid cap": "large & mid cap",
        "flexicap": "flexi cap",
        "flexi cap": "flexi cap",
        "multicap": "multi cap",
        "multi cap": "multi cap",
        "elss": "elss",
        "liquid": "liquid",
        "debt": "debt",
        "hybrid": "hybrid",
        "gilt": "gilt",
    }
