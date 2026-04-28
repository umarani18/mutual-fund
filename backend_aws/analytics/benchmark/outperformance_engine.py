"""Benchmark outperformance calculations."""

from typing import List

from utils.deterministic_formulas import DeterministicFormulas


class OutperformanceEngine:
    @staticmethod
    def calculate_beta(fund_returns: List[float], benchmark_returns: List[float]) -> float:
        return DeterministicFormulas.calculate_beta(fund_returns, benchmark_returns)

    @staticmethod
    def calculate_alpha(fund_return: float, benchmark_return: float, beta: float, risk_free_rate: float) -> float:
        return DeterministicFormulas.calculate_alpha(fund_return, benchmark_return, beta, risk_free_rate)

    @staticmethod
    def calculate_excess_return(fund_return: float, benchmark_return: float) -> float:
        return float(fund_return - benchmark_return)

    @staticmethod
    def calculate_outperformance_frequency(fund_returns: List[float], benchmark_returns: List[float]) -> float:
        if not fund_returns or not benchmark_returns:
            return 0.0
        n = min(len(fund_returns), len(benchmark_returns))
        if n == 0:
            return 0.0
        wins = sum(1 for i in range(n) if fund_returns[i] > benchmark_returns[i])
        return wins / n
