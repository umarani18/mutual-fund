"""Benchmark series provider.

Phase 2 behavior:
- Try real market data from Yahoo Finance chart API.
- Fall back to deterministic synthetic series if remote fetch fails.
"""

from datetime import datetime, timedelta
from typing import Dict, List
import logging
import re
import requests

logger = logging.getLogger(__name__)


_BENCHMARK_TO_SYMBOL = {
    "NIFTY50": "^NSEI",
    "NIFTY_50": "^NSEI",
    "NIFTY 50": "^NSEI",
    "NIFTY 50 TRI": "^NSEI",
    "NIFTY50_TRI": "^NSEI",
    "NIFTY 50 TOTAL RETURN INDEX": "^NSEI",
    "NIFTY500": "^CRSLDX",
    "NIFTY_500": "^CRSLDX",
    "NIFTY 500": "^CRSLDX",
    "NIFTY 500 TRI": "^CRSLDX",
    "NIFTY500_TRI": "^CRSLDX",
    "SENSEX": "^BSESN",
    "NIFTY_NEXT50_TRI": "^NSMIDCP50",
    "NIFTY_MC150_TRI": "^CNXMC",
    "NIFTY_SC250_TRI": "^NSESMLCP250",
    "NIFTY_BANK": "^NSEBANK",
    "NIFTY_IT": "^CNXIT",
    "GOLD": "GC=F",
    "SILVER": "SI=F"
}

class IndexDataService:
    @staticmethod
    def _to_unix(date_str: str) -> int:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        return int(dt.timestamp())

    @classmethod
    def _map_symbol(cls, index_code: str) -> str:
        if not index_code:
            return "^NSEI"
        raw = str(index_code).strip()
        key = raw.upper()

        # Already a Yahoo symbol
        if key.startswith("^"):
            return key

        # Exact alias map first
        if key in _BENCHMARK_TO_SYMBOL:
            return _BENCHMARK_TO_SYMBOL[key]

        # Normalize noisy labels like "NIFTY 50 Total Return Index"
        norm = re.sub(r"[\s\-_]+", " ", key)
        norm = re.sub(r"\b(TOTAL RETURN INDEX|TRI|INDEX)\b", "", norm)
        norm = re.sub(r"\s+", " ", norm).strip()
        if norm in _BENCHMARK_TO_SYMBOL:
            return _BENCHMARK_TO_SYMBOL[norm]

        # Heuristic mapping for common NSE/BSE benchmark names/codes
        if "SENSEX" in key:
            return "^BSESN"
        if "NIFTY" in key and "500" in key:
            return "^CRSLDX"
        if "NIFTY" in key and "50" in key:
            return "^NSEI"
        if "MIDCAP" in key:
            return "^NSEMDCP50"
        if "SMALLCAP" in key:
            return "^CRSLDX"

        # Common non-Yahoo benchmark families/codes: skip remote and use deterministic fallback.
        unsupported_tokens = ("CRISIL", "UNDERLYING", "NIFTY_BPSU", "NIFTY_CB")
        if any(tok in key for tok in unsupported_tokens):
            return ""

        return key

    @classmethod
    def _fetch_yahoo_series(cls, index_code: str, start_date: str, end_date: str) -> List[Dict]:
        symbol = cls._map_symbol(index_code)
        if not symbol:
            return []
        start_unix = cls._to_unix(start_date)
        # period2 is exclusive in Yahoo API, add one day
        end_unix = cls._to_unix(end_date) + 86400
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        params = {
            "period1": start_unix,
            "period2": end_unix,
            "interval": "1d",
            "events": "history",
            "includeAdjustedClose": "true",
        }
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json",
        }
        response = requests.get(url, params=params, headers=headers, timeout=15)
        response.raise_for_status()
        payload = response.json()
        result = (payload.get("chart") or {}).get("result") or []
        if not result:
            return []
        row = result[0]
        timestamps = row.get("timestamp") or []
        closes = (((row.get("indicators") or {}).get("quote") or [{}])[0].get("close") or [])
        series = []
        for ts, close in zip(timestamps, closes):
            if close is None:
                continue
            day = datetime.utcfromtimestamp(int(ts)).date().isoformat()
            series.append({
                "index_code": index_code,
                "date": day,
                "nav": float(close),
                "source": "yahoo_finance",
            })
        return series

    @classmethod
    def _fallback_series(cls, index_code: str, start_date: str, end_date: str) -> List[Dict]:
        """Deterministic fallback to keep analytics endpoint functional."""
        try:
            start = datetime.strptime(start_date, "%Y-%m-%d").date()
            end = datetime.strptime(end_date, "%Y-%m-%d").date()
        except ValueError:
            return []

        if end < start:
            return []

        daily_growth = (1.08 ** (1 / 252.0)) - 1
        value = 100.0
        series: List[Dict] = []
        day = start
        while day <= end:
            if day.weekday() < 5:
                series.append({
                    "index_code": index_code,
                    "date": day.isoformat(),
                    "nav": value,
                    "source": "synthetic_fallback",
                })
                value *= (1.0 + daily_growth)
            day += timedelta(days=1)
        return series

    @staticmethod
    def get_benchmark_nav_series(index_code: str, start_date: str, end_date: str) -> List[Dict]:
        try:
            series = IndexDataService._fetch_yahoo_series(index_code, start_date, end_date)
            if series:
                return series
        except Exception as exc:
            logger.warning("Benchmark fetch failed for %s: %s. Using fallback.", index_code, exc)
        return IndexDataService._fallback_series(index_code, start_date, end_date)
