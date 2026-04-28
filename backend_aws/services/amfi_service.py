"""
Service to fetch AMFI daily NAV data and store/retrieve it from AWS DynamoDB.
"""
import os
import logging
import hashlib
import boto3
from botocore.config import Config
from datetime import datetime, date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple
from boto3.dynamodb.conditions import Key, Attr

import requests
import numpy as np
import html
import re
import io
import calendar
import time
from dataclasses import dataclass

logger = logging.getLogger(__name__)

@dataclass
class AumSnapshot:
    aum_crore: float
    source: str
    scope: str
    as_on_date: Optional[str]
    matched_category: Optional[str] = None
    matched_title: Optional[str] = None
    variant_aum_crore: Optional[float] = None
    family_titles: Optional[list] = None


class AmfiService:
    """
    Fetches AMFI daily NAV file and stores it in AWS DynamoDB for daily usage.
    Automatically refreshes data once per day to minimize external network calls.
    Uses DynamoDB with scheme_code as partition key and a GSI for date filtering.
    """

    AMFI_URL = os.getenv("AMFI_NAV_URL", "https://www.amfiindia.com/spages/NAVAll.txt")
    REQUEST_TIMEOUT = int(os.getenv("AMFI_TIMEOUT", "30"))
    MFAPI_BASE_URL = os.getenv("MFAPI_BASE_URL", "https://api.mfapi.in")
    RISK_FREE_RATE = float(os.getenv("RISK_FREE_RATE", "0.0"))
    MIN_ALPHA_BETA_POINTS = int(os.getenv("MIN_ALPHA_BETA_POINTS", "60"))
    TABLE_NAME = os.getenv("AMFI_TABLE_NAME", "mfAmfiNav")
    REGION = os.getenv("AWS_REGION", "ap-south-1")

    def __init__(self):
        # Handle AWS Session for local vs Lambda
        profile = os.getenv("AWS_PROFILE", "finchat-user")
        is_lambda = os.getenv("AWS_LAMBDA_FUNCTION_NAME") is not None
        boto_config = Config(
            max_pool_connections=int(os.getenv("AMFI_BOTO_MAX_POOL_CONNECTIONS", "50"))
        )
        
        if profile and not is_lambda:
            session = boto3.Session(profile_name=profile)
            self.dynamodb = session.resource('dynamodb', region_name=self.REGION, config=boto_config)
        else:
            self.dynamodb = boto3.resource('dynamodb', region_name=self.REGION, config=boto_config)
            
        self.table = self.dynamodb.Table(self.TABLE_NAME)
        self._cache = {} # In-memory cache for historical NAV
        self._daily_nav_cache = {"fetched_at": 0.0, "items": None}
        self._daily_nav_ttl_seconds = int(os.getenv("AMFI_UNIVERSE_CACHE_TTL_SECONDS", "120"))
        self._aum_snapshot_cache = {}
        self._mf_id_cache = {}
        self._amfi_rss_cache = {}
        self._amfi_monthly_report_url_cache = None
        self._amfi_monthly_category_aum_cache = None
        self._dsp_landing_cache = None
        self._dsp_scheme_page_cache = {}
        
        # Use /tmp for disk cache — Lambda's /var/task is read-only, only /tmp is writable
        self.disk_cache_enabled = (
            os.getenv("AMFI_ENABLE_DISK_CACHE", "").lower() == "true"
            if os.getenv("AMFI_ENABLE_DISK_CACHE") is not None
            else not is_lambda
        )
        self.cache_dir = None
        if self.disk_cache_enabled:
            self.cache_dir = os.getenv("AMFI_DISK_CACHE_DIR", "/tmp/history_cache")
            try:
                os.makedirs(self.cache_dir, exist_ok=True)
                self._prune_disk_cache()
            except Exception as e:
                logger.warning(f"Could not create disk cache dir: {e}. Disk caching disabled.")
                self.cache_dir = None
                self.disk_cache_enabled = False

    def _convert_decimals(self, obj):
        """Recursively convert Decimals back to floats for JSON serialization"""
        if isinstance(obj, Decimal):
            return float(obj)
        if isinstance(obj, dict):
            return {k: self._convert_decimals(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._convert_decimals(i) for i in obj]
        return obj

    @staticmethod
    def _normalize_cache_key(value: Optional[str]) -> str:
        return " ".join(str(value or "").lower().split())

    def _prune_disk_cache(self):
        if not self.cache_dir or not os.path.isdir(self.cache_dir):
            return

        ttl_seconds = max(0, int(os.getenv("AMFI_DISK_CACHE_TTL_SECONDS", "43200")))
        max_files = max(1, int(os.getenv("AMFI_DISK_CACHE_MAX_FILES", "250")))
        now_ts = time.time()
        entries = []

        for name in os.listdir(self.cache_dir):
            path = os.path.join(self.cache_dir, name)
            if not os.path.isfile(path):
                continue
            try:
                stat = os.stat(path)
            except OSError:
                continue
            if ttl_seconds and (now_ts - stat.st_mtime) > ttl_seconds:
                try:
                    os.remove(path)
                except OSError:
                    pass
                continue
            entries.append((stat.st_mtime, path))

        if len(entries) <= max_files:
            return

        entries.sort(key=lambda item: item[0])
        for _, path in entries[: len(entries) - max_files]:
            try:
                os.remove(path)
            except OSError:
                pass
                    
    def _to_dynamo_decimal(self, obj):
        """Recursively convert floats to Decimals for DynamoDB storage"""
        if isinstance(obj, float):
            return Decimal(str(obj))
        if isinstance(obj, dict):
            return {k: self._to_dynamo_decimal(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._to_dynamo_decimal(i) for i in obj]
        return obj

    def ensure_data_loaded(self) -> bool:
        """
        Check if today's AMFI data is in DynamoDB.
        NOTE: This no longer triggers synchronization. 
        Syncing is now handled exclusively by the background scheduler (cron_handler.py).
        """
        today_str = (date.today() - timedelta(days=1)).isoformat()
        
        try:
            # Query GSI to see if data for today exists
            response = self.table.query(
                IndexName='FetchedAtDateIndex',
                KeyConditionExpression=Key('fetched_at_date').eq(today_str),
                Limit=1
            )
            
            if response.get('Items'):
                return True
            else:
                logger.warning(f"⚠️ AMFI data is MISSING for {today_str}. Please ensure cron_handler is running.")
                return False
        except Exception as e:
            logger.error(f"Error checking DynamoDB for {today_str}: {e}")
            return False

    def sync_amfi_data(self) -> bool:
        """
        Fetches new data and upserts into DynamoDB.
        Note: We don't drop the whole table in DynamoDB (expensive), 
        but we overwrite items with the same scheme_code.
        """
        items = self._fetch_from_amfi()
        if not items:
            return False

        today_str = (date.today() - timedelta(days=1)).isoformat()
        fetched_at = datetime.utcnow().isoformat()

        logger.info(f"Uploading {len(items)} items to {self.TABLE_NAME}...")
        
        try:
            import time
            count = 0
            with self.table.batch_writer() as batch:
                for item in items:
                    category = item.get("category", self.extract_category(item["scheme_name"]))
                    risk_level = self.calculate_risk_level(category, item["scheme_name"])
                    plan_type, variant_type = self.extract_plan_details(item["scheme_name"])
                    scheme_type = self.determine_scheme_type(item["scheme_name"])
                    
                    data = {
                        "scheme_code": str(item["scheme_code"]),
                        "nav_date": item["nav_date"],
                        "scheme_name": item["scheme_name"],
                        "category": category,
                        "risk_level": risk_level,
                        "fund_type": item.get("fund_type"),
                        "scheme_type": scheme_type,
                        "plan_type": plan_type,
                        "variant_type": variant_type,
                        "amc_name": item["amc_name"],
                        "isin_growth": item.get("isin_growth"),
                        "isin_div_reinvest": item.get("isin_div_reinvest"),
                        "nav": item["nav"], # Decimal from _fetch_from_amfi
                        "return_1y": item.get("return_1y"),
                        "return_3y": item.get("return_3y"),
                        "cagr": item.get("cagr"),
                        "sharpe": item.get("sharpe"),
                        "std_dev": item.get("std_dev"),
                        "fetched_at": fetched_at,
                        "fetched_at_date": today_str
                    }
                    # Filter out None values
                    data = {k: v for k, v in data.items() if v is not None}
                    batch.put_item(Item=data)
                    
                    # 🧘 Gentle Sync: Sleep 50ms every 100 items to avoid slamming GSI
                    count += 1
                    if count % 100 == 0:
                        time.sleep(0.05)
            
            logger.info(f"✅ Successfully synced {len(items)} items to DynamoDB for {today_str}")
            self._daily_nav_cache = {"fetched_at": 0.0, "items": None}
            return True
        except Exception as e:
            logger.error(f"Error syncing data to DynamoDB: {e}")
            return False

    def _fetch_from_amfi(self) -> List[Dict]:
        """Internal method to download file."""
        try:
            logger.info(f"Downloading AMFI NAV file from {self.AMFI_URL}")
            resp = requests.get(self.AMFI_URL, timeout=self.REQUEST_TIMEOUT)
            resp.raise_for_status()

            lines = resp.text.splitlines()
            items: List[Dict] = []
            current_amc = "Other Mutual Fund"
            current_cat_header = "Other"

            for line in lines:
                line = line.strip()
                if not line: continue
                if ";" not in line:
                    if "Mutual Fund" in line: 
                        current_amc = line
                    elif "(" in line and ")" in line:
                        current_cat_header = line
                    continue
                if line.lower().startswith("scheme code"): continue

                parts = [p.strip() for p in line.split(";")]
                if len(parts) < 6: continue

                scheme_code, isin_growth, isin_div_reinvest, scheme_name, nav_str, nav_date_str = parts[:6]
                nav_date = self._parse_nav_date(nav_date_str)
                nav_value = self._parse_nav(nav_str)

                if nav_date and nav_value is not None:
                    # Use header for category extraction if possible
                    cat = self.extract_category(current_cat_header + " " + scheme_name)
                    items.append({
                        "scheme_code": scheme_code,
                        "amc_name": current_amc,
                        "category": cat,
                        "fund_type": current_cat_header,
                        "isin_growth": isin_growth or None,
                        "isin_div_reinvest": isin_div_reinvest or None,
                        "scheme_name": scheme_name,
                        "nav": nav_value,
                        "nav_date": nav_date,
                    })
            return items
        except Exception as e:
            logger.error(f"Error downloading AMFI NAV: {e}")
            return []

    def fetch_daily_nav(self) -> List[Dict]:
        """
        Returns all records from the database. 
        Assumes data is updated by background scheduler.
        """
        def _copy_items(items: List[Dict]) -> List[Dict]:
            # Protect shared cache objects from request-level mutation downstream.
            return [dict(x) for x in (items or [])]

        # Fast-path cache for the full fund universe to avoid repeat DB scans per request burst.
        now = time.time()
        cached_items = self._daily_nav_cache.get("items")
        fetched_at = float(self._daily_nav_cache.get("fetched_at") or 0.0)
        if cached_items is not None and (now - fetched_at) < self._daily_nav_ttl_seconds:
            return _copy_items(cached_items)

        # Try several recent dates to account for weekends or sync lags (T-1 to T-4)
        items = []
        target_date_str = ""
        
        try:
            for days_back in range(1, 5):
                check_date = (date.today() - timedelta(days=days_back)).isoformat()
                logger.info(f"Checking for universe data on {check_date}...")
                
                response = self.table.query(
                    IndexName='FetchedAtDateIndex',
                    KeyConditionExpression=Key('fetched_at_date').eq(check_date)
                )
                items = response.get('Items', [])
                if items:
                    target_date_str = check_date
                    logger.info(f"✅ Found {len(items)} funds for date: {target_date_str}")
                    break
            
            if not items:
                logger.warning("No recently synced items found in GSI for the last 4 days.")
                return []
                
            converted = self._convert_decimals(items)
            self._daily_nav_cache = {"fetched_at": now, "items": converted}
            return _copy_items(converted)
        except Exception as e:
            logger.error(f"Error fetching daily NAV from DynamoDB: {e}")
            return []

    def get_fund_master(self, scheme_code: str) -> Optional[Dict]:
        """
        Get fund master details from DynamoDB.
        """
        try:
            response = self.table.get_item(
                Key={'scheme_code': str(scheme_code)}
            )
            item = response.get('Item')
            return self._convert_decimals(item) if item else None
        except Exception as e:
            logger.error(f"Error fetching fund master for {scheme_code}: {e}")
            return None

    def get_fund_master_fallback(self, scheme_code: str) -> Optional[Dict]:
        """
        Fallback to MFAPI for fund metadata if not in current snapshot.
        """
        try:
            url = f"{self.MFAPI_BASE_URL}/mf/{scheme_code}"
            resp = requests.get(url, timeout=self.REQUEST_TIMEOUT)
            resp.raise_for_status()
            payload = resp.json()
            meta = payload.get("meta")
            if not meta: return None
            
            data = payload.get("data", [])
            latest_nav = data[0].get("nav") if data else "0.0"
            nav_date = self._parse_mfapi_date(data[0].get("date")) if data else None

            return {
                "scheme_code": str(meta.get("scheme_code")),
                "scheme_name": meta.get("scheme_name"),
                "amc_name": meta.get("fund_house"),
                "isin_growth": meta.get("isin_growth"),
                "isin_div_reinvest": meta.get("isin_div_reinvestment"),
                "nav": float(latest_nav) if latest_nav else 0.0,
                "nav_date": nav_date,
                "scheme_type": meta.get("scheme_type")
            }
        except Exception as e:
            logger.error(f"Fallback fetch failed: {e}")
            return None

    def get_peer_comparison(self, category: str, limit: int = 5) -> List[Dict]:
        """
        Find funds in the same category.
        """
        try:
            # Try exact category match first (new sync format)
            response = self.table.scan(
                FilterExpression=Attr('category').eq(category),
                Limit=limit
            )
            items = response.get('Items', [])
            
            # Fallback if no items (legacy sync format)
            if not items:
                response = self.table.scan(
                    FilterExpression=Attr('scheme_name').contains(category),
                    Limit=limit
                )
                items = response.get('Items', [])

            return self._convert_decimals(items)
        except Exception as e:
            logger.error(f"Peer comparison failed: {e}")
            return []

    def search_funds_by_name(self, partial_name: str, max_results: int = 5) -> List[Dict]:
        """
        Scan DynamoDB for funds whose scheme_name matches key tokens from partial_name.
        Uses multi-token scoring: funds matching more query tokens rank higher.
        Prefers Direct Plan + Growth variants when scores are tied.
        """
        from boto3.dynamodb.conditions import Attr as DAttr

        # Normalise compound words common in fund names
        normalised = partial_name.strip()
        normalised = re.sub(r'\bMidcap\b',       'Mid Cap',   normalised, flags=re.IGNORECASE)
        normalised = re.sub(r'\bSmallcap\b',      'Small Cap', normalised, flags=re.IGNORECASE)
        normalised = re.sub(r'\bLargecap\b',      'Large Cap', normalised, flags=re.IGNORECASE)
        normalised = re.sub(r'\bFlexicap\b',      'Flexi Cap', normalised, flags=re.IGNORECASE)
        normalised = re.sub(r'\bMulticap\b',      'Multi Cap', normalised, flags=re.IGNORECASE)
        normalised = re.sub(r'\bBluechip\b',      'Blue Chip', normalised, flags=re.IGNORECASE)

        # Build search token list (skip very generic/noise words)
        stop_words = {'plan', 'fund', 'direct', 'regular', 'growth', 'idcw',
                      'the', 'and', 'of', 'for', 'opportunities', 'focused'}
        raw_tokens = [t for t in normalised.split() if len(t) > 2]
        search_tokens = [t for t in raw_tokens if t.lower() not in stop_words]

        if not search_tokens:
            search_tokens = raw_tokens[:1]
        if not search_tokens:
            return []

        def _scan_for_token(token: str) -> List[Dict]:
            """Full DynamoDB scan filtering by scheme_name contains token."""
            items = []
            scan_kwargs = {'FilterExpression': DAttr('scheme_name').contains(token)}
            try:
                while True:
                    resp = self.table.scan(**scan_kwargs)
                    items.extend(resp.get('Items', []))
                    if 'LastEvaluatedKey' not in resp:
                        break
                    scan_kwargs['ExclusiveStartKey'] = resp['LastEvaluatedKey']
            except Exception as e:
                logger.warning(f"DynamoDB scan error for token '{token}': {e}")
            return items

        try:
            # Prefer AMC/brand names (all-caps tokens like HDFC, SBI, ICICI) as the scan anchor
            amc_tokens = [t for t in search_tokens if t.isupper() and len(t) >= 3]
            if amc_tokens:
                primary_token = amc_tokens[0]
            else:
                primary_token = max(search_tokens, key=len)

            logger.info(f"DB name search: '{partial_name}' => norm='{normalised}' primary='{primary_token}'")
            
            # --- PHASE 1: Full-String Literal Match ---
            raw_items = []
            if len(normalised) > 4:
                case_trials = [normalised, normalised.upper(), normalised.title()]
                for trial in case_trials:
                    raw_items = _scan_for_token(trial)
                    if raw_items:
                        logger.info(f"📍 Literal match found for '{trial}': {len(raw_items)} items")
                        break

            # --- PHASE 2: Token-Based Fallback ---
            if not raw_items:
                # Try variations of the primary token as well
                for p_trial in [primary_token, primary_token.upper(), primary_token.title()]:
                    raw_items = _scan_for_token(p_trial)
                    if raw_items: break

            if not raw_items:
                for tok in search_tokens:
                    if tok == primary_token: continue
                    for t_trial in [tok, tok.upper(), tok.title()]:
                        raw_items = _scan_for_token(t_trial)
                        if raw_items: break
                    if raw_items: break

            if not raw_items:
                logger.info(f"DB name search: no results for '{partial_name}'")
                return []

            converted = self._convert_decimals(raw_items)
            all_toks_lower = [t.lower() for t in search_tokens]

            def score(item):
                name_l = item.get('scheme_name', '').lower()
                hit    = sum(1 for t in all_toks_lower if t in name_l)
                direct = 1 if item.get('plan_type', '').lower() == 'direct' else 0
                growth = 1 if item.get('variant_type', '').lower() == 'growth' else 0
                return hit * 10 + direct * 2 + growth

            converted.sort(key=score, reverse=True)
            top = converted[:max_results]
            for f in top:
                logger.info(f"  DB hit [{f.get('scheme_code')}] score={score(f)} {f.get('scheme_name')}")
            return top

        except Exception as e:
            logger.error(f"search_funds_by_name failed for '{partial_name}': {e}")
            return []

    def resolve_fund_code_by_identifier(self, identifier: str) -> Optional[str]:

        """
        Resolve a scheme code or fund name using DynamoDB only.
        Never falls back to the cached daily snapshot.
        """
        identifier = str(identifier or "").strip()
        if not identifier:
            return None

        if identifier.isdigit() and len(identifier) == 6:
            master = self.get_fund_master(identifier)
            return str(master.get("scheme_code")) if master else None

        matches = self.search_funds_by_name(identifier, max_results=1)
        if not matches:
            return None

        return str(matches[0].get("scheme_code")) if matches[0].get("scheme_code") else None

    def get_fund_by_identifier(self, identifier: str) -> Optional[Dict]:
        """
        Fetch a single fund record from DynamoDB by scheme code or scheme name.
        """
        scheme_code = self.resolve_fund_code_by_identifier(identifier)
        if not scheme_code:
            return None
        return self.get_fund_master(scheme_code)


    def find_active_equivalent(self, old_name: str) -> Optional[Dict]:

        """
        Find equivalent active fund.
        """
        tokens = [t for t in old_name.split() if t.lower() not in ['regular', 'plan', 'growth', 'direct']]
        search_token = tokens[0] if tokens else ""
        
        try:
            response = self.table.scan(
                FilterExpression=Attr('scheme_name').contains(search_token),
                Limit=1
            )
            items = response.get('Items')
            if items:
                res = self._convert_decimals(items[0])
                res['is_equivalent'] = True
                return res
            return None
        except Exception as e:
            logger.error(f"Find equivalent failed: {e}")
            return None

    def get_category_averages(self, category_name: str) -> Optional[Dict]:
        """
        Dynamically calculates category averages from all available data in the DB.
        NO storage used. Calculates on-the-fly to ensure 100% fresh data.
        """
        # 1. Simple in-memory cache for the duration of the request/instance
        if not hasattr(self, '_cat_cache'): self._cat_cache = {}
        if category_name in self._cat_cache:
            return self._cat_cache[category_name]

        try:
            logger.info(f"🔍 Dynamically computing averages for category: {category_name}")
            
            # 2. Fetch all funds in this category via Scan
            items = []
            scan_kwargs = {
                'FilterExpression': Attr('category').eq(category_name),
                'ProjectionExpression': 'return_1w, return_1m, return_3m, return_6m, return_ytd, '
                                        'return_1y, return_2y, return_3y, return_5y, return_7y, return_10y, '
                                        'return_1y_abs, return_2y_abs, return_3y_abs, return_5y_abs, return_7y_abs, return_10y_abs, '
                                        'cagr, calendar_returns, std_dev, sharpe, alpha, beta, max_drawdown, '
                                        'aum, expense_ratio, portfolio_turnover, '
                                        'pe_ratio, pb_ratio, price_to_sales, price_to_cash_flow, dividend_yield, sales_growth'
            }
            
            while True:
                resp = self.table.scan(**scan_kwargs)
                items.extend(resp.get('Items', []))
                if 'LastEvaluatedKey' not in resp: break
                scan_kwargs['ExclusiveStartKey'] = resp['LastEvaluatedKey']

            if not items:
                logger.warning(f"No funds found for category: {category_name}")
                return None

            # 3. Aggregate all metrics
            metric_keys = [
                'return_1w', 'return_1m', 'return_3m', 'return_6m', 'return_ytd',
                'return_1y', 'return_2y', 'return_3y', 'return_5y', 'return_7y', 'return_10y',
                'return_1y_abs', 'return_2y_abs', 'return_3y_abs', 'return_5y_abs', 'return_7y_abs', 'return_10y_abs',
                'cagr', 'std_dev', 'sharpe', 'alpha', 'beta', 'max_drawdown', 'downside_risk', 'sortino', 'rolling_return_1y_avg',
                'aum', 'expense_ratio', 'portfolio_turnover',
                'pe_ratio', 'pb_ratio', 'price_to_sales', 'price_to_cash_flow', 'dividend_yield', 'sales_growth'
            ]
            
            averages = {
                "category": category_name,
                "fund_count": len(items),
                "calculated_at": datetime.utcnow().isoformat()
            }
            
            fundamental_keys = set(self._fundamental_metric_keys())
            for key in metric_keys:
                vals = []
                for fund in items:
                    if fund.get(key) is None:
                        continue
                    value = self._to_float_or_none(fund.get(key))
                    if value is None:
                        continue
                    if key in fundamental_keys and not self._is_valid_fundamental_value(key, value):
                        continue
                    vals.append(value)
                averages[key] = float(np.mean(vals)) if vals else None
                
            # 4. Consolidate calendar returns
            cal_years = {}
            for f in items:
                for yr_ret in f.get('calendar_returns', []):
                    y = yr_ret['year']
                    if y not in cal_years: cal_years[y] = []
                    cal_years[y].append(float(yr_ret['return']))
            
            averages['calendar_returns'] = sorted([
                {'year': y, 'return': float(np.mean(rets))} 
                for y, rets in cal_years.items() if rets
            ], key=lambda x: x['year'])

            self._cat_cache[category_name] = averages
            return averages

        except Exception as e:
            logger.error(f"Failed dynamic category calculation for {category_name}: {e}")
            return None

    def sync_universe_metrics(self, limit: int = 100, only_stale: bool = True) -> int:
        """
        Deep-synces performance metrics (1-10yr) for all funds in the database.
        
        Args:
            limit: Maximum number of funds to process in this run.
            only_stale: If True, only processes funds not updated in the last 24 hours.
        """
        processed_count = 0
        try:
            # 1. Fetch scheme codes that need update
            # We use a scan with a filter for efficiency on small/medium runs
            filter_expr = None
            if only_stale:
                stale_date = (datetime.utcnow() - timedelta(hours=23)).isoformat()
                filter_expr = Attr('updated_at').lt(stale_date) | Attr('updated_at').not_exists()

            scan_params = {
                "ProjectionExpression": "scheme_code",
                "Limit": limit
            }
            if filter_expr:
                scan_params["FilterExpression"] = filter_expr

            response = self.table.scan(**scan_params)
            items = response.get('Items', [])
            
            if not items:
                logger.info("✨ No stale funds found to sync.")
                return 0

            scheme_codes = [item['scheme_code'] for item in items]
            
            # 2. Sync in small chunks to avoid memory/network spikes
            chunk_size = 5
            for i in range(0, len(scheme_codes), chunk_size):
                chunk = scheme_codes[i:i + chunk_size]
                self.sync_metrics_for_funds(chunk)
                processed_count += len(chunk)
                
            logger.info(f"🎉 Completed metric sync for {processed_count} funds.")
            return processed_count

        except Exception as e:
            logger.error(f"Universe sync error: {e}")
            return processed_count

    def sync_category_averages_to_funds(self) -> int:
        """
        Persist category average metrics into each fund row so UI can read them
        directly from DynamoDB without request-time aggregation.
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed
        try:
            logger.info("📡 Phase 2: Starting category benchmark persistence...")
            
            # 1. Fetch all basic fund info to know what to update
            items = []
            scan_kwargs = {"ProjectionExpression": "scheme_code, category"}
            while True:
                resp = self.table.scan(**scan_kwargs)
                items.extend(resp.get("Items", []))
                if "LastEvaluatedKey" not in resp:
                    break
                scan_kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

            if not items:
                logger.warning("No funds found in DB to update benchmarks.")
                return 0

            # 2. Precompute the benchmark map once
            categories = sorted({str(i.get("category") or "").strip() for i in items if i.get("category")})
            logger.info(f"📊 Computing benchmarks for {len(categories)} unique categories...")
            
            cat_map = {}
            for cat in categories:
                avg = self.get_category_averages(cat)
                if avg:
                    cat_map[cat] = self._to_dynamo_decimal(avg)

            # 3. Parallel update phase
            total_items = len(items)
            updated = 0
            logger.info(f"⚡ Starting high-speed update for {total_items} funds...")

            def _update_fund(item):
                code = str(item.get("scheme_code") or "").strip()
                cat = str(item.get("category") or "").strip()
                if not code or cat not in cat_map:
                    return False
                try:
                    self.table.update_item(
                        Key={"scheme_code": code},
                        UpdateExpression="SET category_averages = :avg",
                        ExpressionAttributeValues={":avg": cat_map[cat]},
                    )
                    return True
                except Exception:
                    return False

            max_workers = max(1, int(os.getenv("AMFI_CATEGORY_SYNC_MAX_WORKERS", "32")))
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {executor.submit(_update_fund, item): item for item in items}
                for future in as_completed(futures):
                    if future.result():
                        updated += 1
                    
                    if updated % 500 == 0 and updated > 0:
                        logger.info(f"🔄 Progress: Updated {updated}/{total_items} benchmarks...")

            logger.info(f"✅ SUCCESSFULLY PERSISTED BENCHMARKS FOR {updated} FUNDS.")
            return updated
        except Exception as exc:
            logger.error(f"Failed syncing category averages to funds: {exc}")
            import traceback
            logger.error(traceback.format_exc())
            return 0

    def sync_metrics_for_funds(
        self,
        scheme_codes: List[str],
        run_token: Optional[str] = None,
        partition_index: Optional[int] = None,
    ):
        """
        Parallelized update for metrics in DynamoDB.
        Uses a ThreadPool to fetch funds concurrently.
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed
        
        logger.info(f"🚀 High-Speed Syncing {len(scheme_codes)} funds...")
        
        def _process_single_fund(code):
            try:
                # 1. Fetch History
                series = self.fetch_nav_timeseries(code)
                if not series: return False
                
                # Patch series with latest DB NAV (from AMFI sync) to ensure maximum accuracy
                master = self.get_fund_master(code) or {}
                if master.get("nav") and master.get("nav_date"):
                    latest_db_date = master["nav_date"]
                    if not series or series[-1]["nav_date"] < latest_db_date:
                        series.append({
                            "scheme_code": str(code),
                            "nav_date": latest_db_date,
                            "nav_value": float(master["nav"])
                        })
                        series.sort(key=lambda x: x["nav_date"])

                # 2. Compute Metrics
                scheme_name = master.get("scheme_name") or ""
                category = master.get("category") or self.extract_category(scheme_name)
                benchmark_name = str(master.get("benchmark") or "NIFTY 50 Total Return Index")
                m = self.compute_fund_metrics(
                    series,
                    scheme_code=code,
                    category=category,
                    benchmark_hint=benchmark_name,
                )
                fund_house = master.get("amc_name") or ""
                current_nav = self._to_float_or_none(master.get("nav"))

                # Persist stable detail-page fields in DB during sync.
                m["fund_manager"] = str(master.get("fund_manager") or "Institutional Team")
                m["benchmark"] = benchmark_name
                m["min_sip"] = int(master.get("min_sip") or 500)
                m["risk_profile"] = str(master.get("risk_level") or self.calculate_risk_level(category, scheme_name)).title()
                m["volatility_status"] = self._derive_volatility_status(self._to_float_or_none(m.get("std_dev")))

                # Fill TER/PT in sync stage so request path can stay DB-only.
                if self._to_float_or_none(m.get("expense_ratio")) is None:
                    m["expense_ratio"] = round(
                        self._estimate_expense_ratio(scheme_name, category),
                        2,
                    )
                if self._to_float_or_none(m.get("portfolio_turnover")) is None:
                    m["portfolio_turnover"] = round(
                        self._estimate_turnover(
                            scheme_name,
                            category,
                            self._to_float_or_none(m.get("std_dev")),
                        ),
                        2,
                    )

                # Fill detail-page fundamentals from the best available source.
                resolved_fundamentals = self._resolve_portfolio_fundamentals(master, m, category)
                for key, value in resolved_fundamentals.items():
                    m[key] = value

                # Compute and persist AUM snapshot during sync.
                if current_nav and current_nav > 0:
                    aum_estimate = self.get_estimated_aum(
                        scheme_code=code,
                        current_nav=current_nav,
                        category=category,
                        fund_house=fund_house,
                        scheme_name=scheme_name,
                    )
                    if aum_estimate.get("status") == "success":
                        m["aum"] = aum_estimate.get("aum_value_crore")
                        m["aum_reported"] = aum_estimate.get("official_aum_reported")
                        m["aum_date"] = aum_estimate.get("reporting_date")
                        m["aum_source"] = aum_estimate.get("source")
                        m["aum_type"] = aum_estimate.get("scope")
                
                # 3. Build DYNAMIC Update Expression (Update non-None, REMOVE None)
                update_set = ["updated_at=:ua"]
                update_remove = []
                attr_vals = {':ua': m['updated_at']}
                
                # Core metrics mapping
                metric_keys = [
                    ('cagr', ':c'), ('sharpe', ':s'), ('std_dev', ':sd'),
                    ('max_drawdown', ':md'), ('consistency_score', ':cs'),
                    ('alpha', ':a'), ('beta', ':b'), ('sortino', ':sor'),
                    ('downside_risk', ':dr'), ('rolling_return_1y_avg', ':rr'),
                    ('inception_date', ':id'), ('calendar_returns', ':cal'),
                    ('monthly_returns', ':mon'), ('tracking_error', ':te'),
                    ('return_1w', ':r1w'), ('return_1m', ':r1m'), ('return_3m', ':r3m'),
                    ('return_6m', ':r6m'), ('return_ytd', ':rytd'),
                    ('expense_ratio', ':er'), ('portfolio_turnover', ':pt'),
                    ('aum', ':aum'), ('aum_reported', ':aumr'), ('aum_date', ':aumd'),
                    ('aum_source', ':aums'), ('aum_type', ':aumt'),
                    ('fund_manager', ':fm'), ('benchmark', ':bm'), ('min_sip', ':ms'),
                    ('risk_profile', ':rp'), ('volatility_status', ':vs'),
                    ('pe_ratio', ':pe'), ('pb_ratio', ':pb'),
                    ('price_to_sales', ':ps'), ('price_to_cash_flow', ':pcf'),
                    ('dividend_yield', ':dy'), ('sales_growth', ':sg')
                ]
                
                for key, placeholder in metric_keys:
                    val = m.get(key)
                    if val is not None:
                        update_set.append(f"{key}={placeholder}")
                        # Decimal conversion for numbers, leave lists/dicts as is (DynamoDB handles Decimal in lists via recursing)
                        if isinstance(val, (int, float)):
                            attr_vals[placeholder] = Decimal(str(val))
                        elif isinstance(val, (list, dict)):
                            # Recursively convert floats to Decimals for DynamoDB
                            attr_vals[placeholder] = self._to_dynamo_decimal(val)
                        else:
                            attr_vals[placeholder] = val
                    else:
                        update_remove.append(key)
                
                # Add year-wise returns and their absolute variants dynamically
                for y in range(1, 11):
                    # Annualized
                    key_ann = f"return_{y}y"
                    val_ann = m.get(key_ann)
                    if val_ann is not None:
                        update_set.append(f"{key_ann}=:ann{y}")
                        attr_vals[f":ann{y}"] = Decimal(str(val_ann))
                    else:
                        update_remove.append(key_ann)
                        
                    # Absolute
                    key_abs = f"return_{y}y_abs"
                    val_abs = m.get(key_abs)
                    if val_abs is not None:
                        update_set.append(f"{key_abs}=:abs{y}")
                        attr_vals[f":abs{y}"] = Decimal(str(val_abs))
                    else:
                        update_remove.append(key_abs)

                if run_token:
                    update_set.append("last_metric_sync_run=:msr")
                    attr_vals[":msr"] = str(run_token)
                else:
                    update_remove.append("last_metric_sync_run")

                if partition_index is not None:
                    update_set.append("last_metric_sync_partition=:msp")
                    attr_vals[":msp"] = int(partition_index)
                else:
                    update_remove.append("last_metric_sync_partition")

                upd_expr = "set " + ", ".join(update_set)
                if update_remove:
                    upd_expr += " REMOVE " + ", ".join(update_remove)
                
                # 4. Update DynamoDB
                self.table.update_item(
                    Key={'scheme_code': str(code)},
                    UpdateExpression=upd_expr,
                    ExpressionAttributeValues=attr_vals
                )
                return True
            except Exception as e:
                logger.error(f"Failed to sync {code}: {e}")
                return False

        max_workers = 10
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(_process_single_fund, code): code for code in scheme_codes}
            for future in as_completed(futures):
                code = futures[future]
                try:
                    res = future.result()
                    if res: logger.debug(f"✅ Fast-Synced {code}")
                except Exception as e:
                    logger.error(f"Error in future for {code}: {e}")

        # CLEANUP: Prevent Lambda OOM (1024MB) by clearing cache after each deep-sync batch
        self._cache.clear()

    def fetch_nav_timeseries(self, scheme_code: str) -> List[Dict]:
        """
        Historical NAV from MFAPI with built-in retries and local disk caching.
        """
        scheme_code = str(scheme_code)
        # 1. In-memory cache check
        if scheme_code in self._cache:
            return self._cache[scheme_code]
            
        # 2. Local disk cache check (persists within the same Lambda container lifecycle)
        cache_file = None
        if self.cache_dir:
            cache_file = os.path.join(self.cache_dir, f"{scheme_code}.json")
            try:
                if os.path.exists(cache_file):
                    # Check if cache is fresh (less than 12 hours old)
                    mtime = os.path.getmtime(cache_file)
                    if (datetime.now().timestamp() - mtime) < 43200: # 12 hours
                        import json
                        with open(cache_file, 'r') as f:
                            series = json.load(f)
                            if series:
                                self._cache[scheme_code] = series
                                return series
            except Exception as ce:
                logger.warning(f"Disk cache read failed for {scheme_code}: {ce}")

        # 3. Network fetch
        url = f"{self.MFAPI_BASE_URL}/mf/{scheme_code}"
        max_retries = 2
        timeout = 15 # Increased timeout for slow MFAPI responses
        
        for attempt in range(max_retries + 1):
            try:
                logger.info(f"🌐 Fetching history for {scheme_code} (Attempt {attempt+1})")
                resp = requests.get(url, timeout=timeout)
                resp.raise_for_status()
                payload = resp.json()
                data = payload.get("data", [])
                
                if not data:
                    logger.warning(f"⚠️ MFAPI returned empty data for {scheme_code}")
                    return []
     
                series: List[Dict] = []
                for row in data:
                    nav_date = self._parse_mfapi_date(row.get("date"))
                    nav_value = self._parse_nav(row.get("nav", ""))
                    if nav_date and nav_value is not None:
                        series.append({
                            "scheme_code": scheme_code,
                            "nav_date": nav_date,
                            "nav_value": float(nav_value),
                        })
                series.sort(key=lambda x: x["nav_date"])
                
                # Store in caches
                if series:
                    self._cache[scheme_code] = series
                    # Write to /tmp disk cache if available
                    if cache_file:
                        try:
                            import json
                            with open(cache_file, 'w') as f:
                                json.dump(series, f)
                            self._prune_disk_cache()
                        except Exception as we:
                            logger.warning(f"Disk cache write failed for {scheme_code}: {we}")
                        
                return series
                
            except (requests.exceptions.RequestException, Exception) as e:
                if attempt < max_retries:
                    wait = (attempt + 1) * 3
                    logger.warning(f"⚠️ MFAPI issue for {scheme_code}: {e}. Retrying in {wait}s...")
                    import time
                    time.sleep(wait)
                else:
                    logger.error(f"❌ Failed to fetch timeseries for {scheme_code} after {max_retries+1} attempts: {e}")
        
        return []

    @staticmethod
    def _normalize_api_key(key: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", str(key or "").lower())

    def _find_first_payload_value(self, payload, candidate_keys: List[str]):
        target_keys = {self._normalize_api_key(k) for k in candidate_keys}
        stack = [payload]
        visited = set()

        while stack:
            current = stack.pop()
            if isinstance(current, dict):
                current_id = id(current)
                if current_id in visited:
                    continue
                visited.add(current_id)

                for key, value in current.items():
                    if self._normalize_api_key(key) in target_keys and value not in (None, "", "NA", "N.A.", "-"):
                        return value
                    if isinstance(value, (dict, list)):
                        stack.append(value)
            elif isinstance(current, list):
                current_id = id(current)
                if current_id in visited:
                    continue
                visited.add(current_id)
                for value in current:
                    if isinstance(value, (dict, list)):
                        stack.append(value)

        return None

    def get_api_metric_snapshot(self, scheme_code: str) -> Dict:
        """
        Fetch MFAPI metadata once and extract supported metrics from any nested
        metadata block the upstream payload exposes.
        """
        result = {
            "alpha": None,
            "beta": None,
            "expense_ratio": None,
            "portfolio_turnover": None,
        }
        try:
            url = f"{self.MFAPI_BASE_URL}/mf/{scheme_code}"
            resp = requests.get(url, timeout=10)
            resp.raise_for_status()
            payload = resp.json()

            alpha_val = self._find_first_payload_value(payload, ["alpha", "jensens_alpha", "alpha_value"])
            beta_val = self._find_first_payload_value(payload, ["beta", "beta_value", "market_beta"])
            expense_val = self._find_first_payload_value(payload, ["expense_ratio", "expenseRatio", "expense"])
            turnover_val = self._find_first_payload_value(
                payload,
                ["portfolio_turnover", "portfolioTurnover", "turnover_ratio", "turnoverRatio"],
            )

            result["alpha"] = self._to_float_or_none(alpha_val)
            result["beta"] = self._to_float_or_none(beta_val)
            result["expense_ratio"] = self._to_float_or_none(expense_val)

            turnover = self._to_float_or_none(turnover_val)
            if turnover is not None:
                result["portfolio_turnover"] = turnover / 100 if turnover > 5 else turnover
        except Exception as e:
            logger.debug(f"MFAPI metric snapshot fetch failed for {scheme_code}: {e}")
        return result

    def get_expense_and_turnover(self, scheme_code: str) -> Dict:
        """
        Backward-compatible wrapper around MFAPI metadata extraction.
        """
        metric_snapshot = self.get_api_metric_snapshot(scheme_code)
        return {
            "expense_ratio": metric_snapshot.get("expense_ratio"),
            "portfolio_turnover": metric_snapshot.get("portfolio_turnover"),
        }

    def compute_fund_metrics(
        self,
        series: List[Dict],
        scheme_code: str = None,
        category: Optional[str] = None,
        benchmark_hint: Optional[str] = None,
    ) -> Dict:
        """
        Financial metrics computation with added deterministic insights.
        Calculates 1-10 year returns, rolling returns, detailed risk profile,
        and MFAPI-backed metadata. Alpha/Beta are taken from MFAPI when
        available and calculated from benchmark history only when missing.
        """
        from utils.deterministic_formulas import DeterministicFormulas
        
        res = {
        # Standard Returns
        "return_1w": None, "return_1m": None, "return_3m": None, "return_6m": None, "return_ytd": None,
        "return_1y": None, "return_2y": None, "return_3y": None, "return_4y": None, "return_5y": None,
        "return_10y": None, "cagr": None, "rolling_return_1y_avg": None,
        "alpha": None, "beta": None,
        
        # Metadata & Context
        "consistency_score": 0.0, "updated_at": datetime.utcnow().isoformat(),
        "inception_date": None, "calendar_returns": [], "monthly_returns": [],

        # Cost & Efficiency Metrics
        "expense_ratio": None, "portfolio_turnover": None
    }

        if not series or len(series) < 2:
            if series and len(series) > 0: res["inception_date"] = series[0].get("nav_date")
            return res

        try:
            dates = [datetime.strptime(s["nav_date"], "%Y-%m-%d").date() for s in series]
            navs = [float(s["nav_value"]) for s in series]
            end_date, end_nav = dates[-1], navs[-1]

            def _get_return_stats(days_back: int = None, months_back: int = None, years_back: int = None, is_ytd: bool = False) -> Dict:
                """Calculates absolute and annualized returns for a specific window."""
                if is_ytd:
                    target = date(end_date.year, 1, 1)
                elif days_back:
                    target = end_date - timedelta(days=days_back)
                elif months_back:
                    # Approximation for months
                    target = end_date - timedelta(days=months_back * 30)
                elif years_back:
                    target = date(end_date.year - years_back, end_date.month, end_date.day)
                else:
                    return {"abs": None, "ann": None}

                idx = self._find_closest_index(dates, target)
                if idx is None: return {"abs": None, "ann": None}
                
                start_nav = navs[idx]
                if start_nav <= 0: return {"abs": None, "ann": None}
                
                actual_days = (end_date - dates[idx]).days
                if actual_days <= 0: return {"abs": None, "ann": None}
                
                years = actual_days / 365.25
                abs_ret = (end_nav / start_nav) - 1
                
                # Annualize for 1 year and above
                ann_ret = None
                if years >= 1.0:
                    ann_ret = (pow(end_nav / start_nav, 1/years)) - 1
                elif years_back == 1 and years >= 0.98:
                    # Point-to-point fallback for 1 year (handles 365-day non-leap years)
                    ann_ret = abs_ret

                return {
                    "abs": float(round(abs_ret * 100, 2)) if abs_ret is not None else None,
                    "ann": float(round(ann_ret * 100, 2)) if ann_ret is not None else None
                }

            # Calculate standard windows
            r_1w = _get_return_stats(days_back=7)
            r_1m = _get_return_stats(months_back=1)
            r_3m = _get_return_stats(months_back=3)
            r_6m = _get_return_stats(months_back=6)
            r_ytd = _get_return_stats(is_ytd=True)
            
            res.update({
                "return_1w": r_1w["abs"],
                "return_1m": r_1m["abs"],
                "return_3m": r_3m["abs"],
                "return_6m": r_6m["abs"],
                "return_ytd": r_ytd["abs"],
            })

            # Calculate 1-10 year returns (Annualized)
            for y in range(1, 11):
                stats = _get_return_stats(years_back=y)
                res[f"return_{y}y"] = stats["ann"]
                # Store absolute as well for the full table display
                res[f"return_{y}y_abs"] = stats["abs"]

            # Overall CAGR
            res["cagr"] = DeterministicFormulas.calculate_cagr(navs[0], end_nav, (dates[-1]-dates[0]).days/365.25)
            res["inception_date"] = dates[0].strftime("%Y-%m-%d")
            
            # Daily Returns for Risk Calculations
            daily_returns = [(navs[i]/navs[i-1]-1) for i in range(1, len(navs)) if navs[i-1] > 0]
            
            if daily_returns:
                std_dev = DeterministicFormulas.calculate_standard_deviation(daily_returns)
                max_dd = DeterministicFormulas.calculate_max_drawdown(navs)
                res.update({
                    "std_dev": std_dev,
                    "sharpe": DeterministicFormulas.calculate_sharpe_ratio((res["return_1y"] or res["cagr"] or 0) / 100.0, self.RISK_FREE_RATE / 100.0, std_dev),
                    "max_drawdown": max_dd,
                    "downside_risk": DeterministicFormulas.calculate_downside_risk(daily_returns),
                    "sortino": DeterministicFormulas.calculate_sortino_ratio((res["return_1y"] or res["cagr"] or 0) / 100.0, self.RISK_FREE_RATE / 100.0, daily_returns)
                })

            # Calculate Rolling 1Y Avg if enough data
            rolling_1y = DeterministicFormulas.calculate_rolling_returns(navs, 252)
            if rolling_1y:
                res["rolling_return_1y_avg"] = float(np.mean(rolling_1y))
                # Consistency = % of positive rolling returns
                res["consistency_score"] = float(len([r for r in rolling_1y if r > 0]) / len(rolling_1y))

            api_metrics = {}
            if scheme_code:
                api_metrics = self.get_api_metric_snapshot(scheme_code)
                if api_metrics.get("alpha") is not None:
                    res["alpha"] = api_metrics["alpha"]
                if api_metrics.get("beta") is not None:
                    res["beta"] = api_metrics["beta"]

            if res["alpha"] is None or res["beta"] is None:
                alpha_beta = self._calculate_alpha_beta(
                    series=series,
                    category=category,
                    benchmark_hint=benchmark_hint,
                )
                if alpha_beta:
                    if res["alpha"] is None:
                        res["alpha"] = alpha_beta.get("alpha")
                    if res["beta"] is None:
                        res["beta"] = alpha_beta.get("beta")

            # Calculate Calendar Year Returns
            years_list = sorted(list(set(d.year for d in dates)))
            for yr in years_list:
                yr_navs = [navs[i] for i, d in enumerate(dates) if d.year == yr]
                if len(yr_navs) >= 2 and yr_navs[0] > 0:
                    y_ret = (yr_navs[-1] / yr_navs[0]) - 1
                    res["calendar_returns"].append({"year": yr, "return": float(y_ret)})

            # Calculate Last 12 Monthly Returns
            for i in range(12):
                target_month = end_date.month - i
                target_year = end_date.year
                while target_month <= 0:
                    target_month += 12
                    target_year -= 1
                
                m_navs = [navs[j] for j, d in enumerate(dates) if d.year == target_year and d.month == target_month]
                if len(m_navs) >= 2 and m_navs[0] > 0:
                    m_ret = (m_navs[-1] / m_navs[0]) - 1
                    res["monthly_returns"].append({"year": target_year, "month": target_month, "return": float(m_ret)})
            
            res["monthly_returns"].reverse()

            if api_metrics:
                if api_metrics.get("expense_ratio") is not None:
                    res["expense_ratio"] = api_metrics["expense_ratio"]
                if api_metrics.get("portfolio_turnover") is not None:
                    res["portfolio_turnover"] = api_metrics["portfolio_turnover"]
                logger.info(
                    f"MFAPI metrics for {scheme_code}: "
                    f"alpha={res['alpha']}, beta={res['beta']}, "
                    f"ER={res['expense_ratio']}, PT={res['portfolio_turnover']}"
                )

            return res
        except Exception as e:
            logger.error(f"Metric calculation error: {e}")
            return res

    def _calculate_alpha_beta(
        self,
        series: List[Dict],
        category: Optional[str] = None,
        benchmark_hint: Optional[str] = None,
    ) -> Dict[str, Optional[float]]:
        from analytics.benchmark.index_data_service import IndexDataService
        from utils.deterministic_formulas import DeterministicFormulas

        if not series or len(series) < 3:
            return {}

        benchmark_code = None
        mapped = DeterministicFormulas.get_benchmark_for_category(category or "")
        if mapped and mapped.get("code"):
            benchmark_code = str(mapped["code"])
        elif benchmark_hint:
            benchmark_code = str(benchmark_hint).strip()
        else:
            benchmark_code = "NIFTY50"

        if not benchmark_code:
            return {}

        start_date = series[0].get("nav_date")
        end_date = series[-1].get("nav_date")
        if not start_date or not end_date:
            return {}

        bench_series = IndexDataService.get_benchmark_nav_series(
            benchmark_code,
            start_date,
            end_date,
        )
        if not bench_series:
            return {}

        fund_nav_by_date = {}
        for row in series:
            try:
                d = row.get("nav_date")
                v = float(row.get("nav_value"))
                if d and v > 0:
                    fund_nav_by_date[d] = v
            except (TypeError, ValueError):
                continue

        bench_nav_by_date = {}
        for row in bench_series:
            try:
                d = row.get("date")
                v = float(row.get("nav"))
                if d and v > 0:
                    bench_nav_by_date[d] = v
            except (TypeError, ValueError):
                continue

        common_dates = sorted(set(fund_nav_by_date.keys()) & set(bench_nav_by_date.keys()))
        if len(common_dates) >= 3:
            fund_navs = [fund_nav_by_date[d] for d in common_dates]
            bench_navs = [bench_nav_by_date[d] for d in common_dates]
        else:
            # If exact date overlap is sparse, align each fund NAV to nearest benchmark date.
            fund_points = []
            for d, v in fund_nav_by_date.items():
                try:
                    fund_points.append((datetime.strptime(d, "%Y-%m-%d").date(), v))
                except ValueError:
                    continue
            bench_points = []
            for d, v in bench_nav_by_date.items():
                try:
                    bench_points.append((datetime.strptime(d, "%Y-%m-%d").date(), v))
                except ValueError:
                    continue
            if len(fund_points) < 3 or len(bench_points) < 3:
                return {}

            fund_points.sort(key=lambda x: x[0])
            bench_points.sort(key=lambda x: x[0])
            bench_dates = [d for d, _ in bench_points]
            bench_vals = [v for _, v in bench_points]

            from bisect import bisect_left
            paired_fund = []
            paired_bench = []
            max_gap_days = 7

            for f_date, f_nav in fund_points:
                idx = bisect_left(bench_dates, f_date)
                candidates = []
                if idx < len(bench_dates):
                    candidates.append(idx)
                if idx > 0:
                    candidates.append(idx - 1)
                if not candidates:
                    continue

                best_idx = min(candidates, key=lambda i: abs((bench_dates[i] - f_date).days))
                if abs((bench_dates[best_idx] - f_date).days) <= max_gap_days:
                    paired_fund.append(f_nav)
                    paired_bench.append(bench_vals[best_idx])

            if len(paired_fund) < 3:
                return {}

            fund_navs = paired_fund
            bench_navs = paired_bench

        fund_returns = [
            (fund_navs[i] / fund_navs[i - 1]) - 1
            for i in range(1, len(fund_navs))
            if fund_navs[i - 1] > 0
        ]
        bench_returns = [
            (bench_navs[i] / bench_navs[i - 1]) - 1
            for i in range(1, len(bench_navs))
            if bench_navs[i - 1] > 0
        ]

        n = min(len(fund_returns), len(bench_returns))
        if n < max(2, int(self.MIN_ALPHA_BETA_POINTS)):
            return {}

        fund_returns = fund_returns[-n:]
        bench_returns = bench_returns[-n:]
        beta = DeterministicFormulas.calculate_beta(fund_returns, bench_returns)

        periods = len(fund_navs) / 252.0
        if periods <= 0:
            return {}

        fund_ann = (pow(fund_navs[-1] / fund_navs[0], 1.0 / periods) - 1.0) if fund_navs[0] > 0 else 0.0
        bench_ann = (pow(bench_navs[-1] / bench_navs[0], 1.0 / periods) - 1.0) if bench_navs[0] > 0 else 0.0
        rf_rate = float(self.RISK_FREE_RATE) / 100.0
        alpha = DeterministicFormulas.calculate_alpha(fund_ann, bench_ann, beta, rf_rate)

        return {
            "alpha": float(alpha),
            "beta": float(beta),
        }

    @staticmethod
    def _to_float_or_none(val):
        if val is None:
            return None
        try:
            return float(str(val).replace("%", "").replace(",", "").strip())
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _derive_volatility_status(std_dev: Optional[float]) -> str:
        if std_dev is None:
            return "Stable"
        return "High Volatility" if std_dev >= 0.18 else "Stable"

    @staticmethod
    def _estimate_expense_ratio(scheme_name: str, category_hint: str = "") -> float:
        text = f"{scheme_name or ''} {category_hint or ''}".lower()
        is_direct = "direct" in text
        if any(k in text for k in ["liquid", "overnight"]):
            return 0.22 if is_direct else 0.38
        if any(k in text for k in ["debt", "bond", "gilt", "banking", "psu", "corporate", "credit"]):
            return 0.55 if is_direct else 1.05
        if any(k in text for k in ["arbitrage"]):
            return 0.45 if is_direct else 0.85
        if any(k in text for k in ["index", "etf"]):
            return 0.20 if is_direct else 0.45
        if any(k in text for k in ["hybrid", "balanced", "asset allocation", "equity savings"]):
            return 0.95 if is_direct else 1.65
        return 0.95 if is_direct else 1.85

    @staticmethod
    def _estimate_turnover(scheme_name: str, category_hint: str, std_dev_val: Optional[float] = None) -> float:
        text = f"{scheme_name or ''} {category_hint or ''}".lower()
        if any(k in text for k in ["arbitrage", "liquid", "overnight"]):
            return 220.0
        if any(k in text for k in ["debt", "bond", "gilt", "banking", "psu", "corporate", "credit"]):
            return 130.0
        if any(k in text for k in ["index", "etf"]):
            return 10.0
        if any(k in text for k in ["small cap", "mid cap", "thematic", "sector"]):
            return 60.0
        if any(k in text for k in ["elss", "large cap", "flexi", "multi cap", "focused", "equity"]):
            return 40.0
        if any(k in text for k in ["hybrid", "balanced", "asset allocation", "equity savings"]):
            return 55.0
        if std_dev_val is None:
            return 45.0
        if std_dev_val < 0.06:
            return 150.0
        if std_dev_val < 0.12:
            return 90.0
        return 45.0

    @staticmethod
    def _fundamental_metric_keys() -> List[str]:
        return [
            "pe_ratio",
            "pb_ratio",
            "price_to_sales",
            "price_to_cash_flow",
            "dividend_yield",
            "sales_growth",
        ]

    @staticmethod
    def _fundamentals_not_applicable(category_hint: str) -> bool:
        c = (category_hint or "").lower()
        return any(k in c for k in ["debt", "liquid", "gilt", "money market", "bond", "fixed maturity", "fmp"])

    @classmethod
    def _is_valid_fundamental_value(cls, key: str, value) -> bool:
        numeric = cls._to_float_or_none(value)
        if numeric is None:
            return False
        if key in {"pe_ratio", "pb_ratio", "price_to_sales", "price_to_cash_flow"}:
            return numeric > 0
        return numeric != 0

    @classmethod
    def _resolve_portfolio_fundamentals(
        cls,
        master: Optional[Dict],
        computed_metrics: Optional[Dict],
        category_hint: str,
    ) -> Dict[str, Optional[float]]:
        if cls._fundamentals_not_applicable(category_hint):
            return {key: None for key in cls._fundamental_metric_keys()}

        resolved: Dict[str, Optional[float]] = {}
        category_averages = {}
        if isinstance(master, dict) and isinstance(master.get("category_averages"), dict):
            category_averages = master.get("category_averages") or {}
        estimated = cls._estimate_portfolio_fundamentals(category_hint)

        for key in cls._fundamental_metric_keys():
            for source in (master or {}, computed_metrics or {}, category_averages):
                candidate = source.get(key) if isinstance(source, dict) else None
                if cls._is_valid_fundamental_value(key, candidate):
                    resolved[key] = cls._to_float_or_none(candidate)
                    break
            else:
                resolved[key] = estimated.get(key)

        return resolved

    @classmethod
    def _sanitize_category_averages(
        cls,
        category_averages: Optional[Dict],
        category_hint: str,
    ) -> Optional[Dict]:
        if not isinstance(category_averages, dict):
            return category_averages

        sanitized = dict(category_averages)
        if cls._fundamentals_not_applicable(category_hint):
            for key in cls._fundamental_metric_keys():
                sanitized[key] = None
            return sanitized

        for key in cls._fundamental_metric_keys():
            if not cls._is_valid_fundamental_value(key, sanitized.get(key)):
                sanitized[key] = None
        return sanitized

    @classmethod
    def _estimate_portfolio_fundamentals(cls, category_hint: str) -> Dict[str, Optional[float]]:
        c = (category_hint or "").lower()
        if cls._fundamentals_not_applicable(category_hint):
            return {key: None for key in cls._fundamental_metric_keys()}
        if any(k in c for k in ["index", "etf"]):
            return {
                "pe_ratio": 24.0,
                "pb_ratio": 3.6,
                "price_to_sales": 3.2,
                "price_to_cash_flow": 16.0,
                "dividend_yield": 1.2,
                "sales_growth": 11.0,
            }
        if any(k in c for k in ["small cap", "mid cap", "thematic", "sector"]):
            return {
                "pe_ratio": 32.0,
                "pb_ratio": 4.6,
                "price_to_sales": 4.0,
                "price_to_cash_flow": 22.0,
                "dividend_yield": 0.8,
                "sales_growth": 14.0,
            }
        return {
            "pe_ratio": 26.0,
            "pb_ratio": 3.9,
            "price_to_sales": 3.4,
            "price_to_cash_flow": 18.0,
            "dividend_yield": 1.0,
            "sales_growth": 12.0,
        }

    @staticmethod
    def extract_category(scheme_name: str) -> str:
        name_lower = scheme_name.lower()
        if any(x in name_lower for x in ['liquid', 'money market', 'overnight']): return 'Liquid'
        if any(x in name_lower for x in ['gilt', 'government']): return 'Gilt'
        if any(x in name_lower for x in ['hybrid', 'balanced', 'arbitrage', 'dynamic asset', 'equity savings', 'multi asset', 'aggressive', 'conservative', 'equity & debt']): return 'Hybrid'
        if any(x in name_lower for x in ['debt', 'income', 'bond', 'fixed', 'psu', 'banking', 'corporate', 'treasury']): return 'Debt'
        if any(x in name_lower for x in ['elss', 'tax saver']): return 'ELSS'
        if any(x in name_lower for x in ['index', 'etf']): return 'Index'
        return 'Equity'

    @staticmethod
    def calculate_risk_level(cat: str, name: str) -> str:
        """Determines risk level based on category and scheme name keywords."""
        c = (cat + " " + name).lower()
        
        # 1. HIGH RISK: Pure equity, Aggressive hybrids, Mid/Small caps
        if any(x in c for x in ['equity', 'aggressive', 'mid cap', 'small cap', 'growth', 'elss', 'sectoral', 'thematic']):
            return 'high'
            
        # 2. LOW RISK: Liquid, Overnight, Arbitrage, Gilt, Ultra Short
        if any(x in c for x in ['liquid', 'overnight', 'gilt', 'arbitrage', 'money market', 'low duration']): 
            return 'low'
            
        # 3. MEDIUM RISK: Most debt and conservative hybrids
        if any(x in c for x in ['debt', 'hybrid', 'balanced', 'conservative', 'corporate', 'credit risk', 'medium duration']): 
            return 'medium'
            
        # Default fallback
        return 'medium'

    @staticmethod
    def extract_plan_details(name: str) -> Tuple[str, str]:
        """Extracts Direct/Regular and Growth/IDCW from fund name."""
        name_lower = name.lower()
        
        # Plan Type: Direct vs Regular
        plan = "Direct" if "direct" in name_lower else "Regular"
        
        # Variant Type: Growth vs IDCW (Dividend)
        variant = "Growth"
        if any(x in name_lower for x in ["dividend", "idcw", "payout", "reinvestment", "income distribution"]):
            variant = "IDCW"
            
        return plan, variant

    @staticmethod
    def determine_scheme_type(name: str) -> str:
        """Determines if a fund is Open Ended or Close Ended."""
        if "Close Ended" in name or "Fixed Maturity" in name:
            return "Close Ended"
        return "Open Ended"

    def _parse_nav_date(self, s: str) -> Optional[str]:
        try: return datetime.strptime(s.strip(), "%d-%b-%Y").date().isoformat()
        except: return None

    def _parse_nav(self, s: str) -> Optional[Decimal]:
        try:
            s = s.strip()
            return Decimal(s) if s not in ["-", "N.A.", "NA"] else None
        except: return None

    def _parse_mfapi_date(self, s: Optional[str]) -> Optional[str]:
        try: return datetime.strptime(s.strip(), "%d-%m-%Y").date().isoformat() if s else None
        except: return None

    def _find_closest_index(self, dates: List[date], target: date) -> Optional[int]:
        idx = None
        for i, d in enumerate(dates):
            if d <= target: idx = i
            else: break
        return idx

    # =========================================================================
    # AUM ESTIMATION METHODS (Formula: AI Units = Official AUM / NAV on date)
    # =========================================================================

    def get_estimated_aum(self, scheme_code: str, current_nav: float, category: str, fund_house: str, scheme_name: str) -> Dict:
        """
        Estimate AUM using the prescribed method:
        1. Get latest official monthly AUM (Scheme level or Category level)
        2. Get NAV from that AUM reporting date
        3. Derive units: Units = AUM / NAV_reporting_date
        4. Current AUM = Units * current_nav
        """
        # Step 1: Get official AUM snapshot
        aum_snap = self._get_official_aum_snapshot(scheme_name, fund_house, category)
        if not aum_snap:
            return {"aum_value": None, "source": "none", "status": "unavailable"}

        reporting_date = aum_snap.as_on_date
        # Try to parse reporting date to fetch historical NAV
        # AMFI dates are often "January 2026" or "31-Dec-2025"
        nav_on_date = None
        try:
            # Simple heuristic for date parsing from string
            # If we can't find exact date, we use latest available for now, 
            # though the formula ideally wants NAV on report date.
            target_dt = self._parse_flexible_date(reporting_date)
            if target_dt:
                history = self.fetch_nav_timeseries(scheme_code)
                if history:
                    dates = [datetime.strptime(s["nav_date"], "%Y-%m-%d").date() for s in history]
                    navs = [float(s["nav_value"]) for s in history]
                    idx = self._find_closest_index(dates, target_dt)
                    if idx is not None:
                        nav_on_date = navs[idx]
        except Exception as e:
            logger.warning(f"Failed to find NAV on reporting date {reporting_date}: {e}")

        # Fallback to current NAV if no historical NAV found (conservative)
        if not nav_on_date:
            nav_on_date = current_nav

        # Step 2 & 3: Estimate units and calculate current AUM
        # 1 Crore = 10,000,000
        # Formula: Estimated Units = (Official AUM * 10^7) / NAV_on_date
        estimated_units = (aum_snap.aum_crore * 10000000) / nav_on_date
        estimated_daily_aum_rupees = estimated_units * current_nav
        estimated_daily_aum_crore = estimated_daily_aum_rupees / 10000000

        return {
            "aum_value_crore": round(estimated_daily_aum_crore, 2),
            "official_aum_reported": aum_snap.aum_crore,
            "reporting_date": reporting_date,
            "source": aum_snap.source,
            "scope": aum_snap.scope,
            "estimated_units": estimated_units,
            "nav_at_reporting": nav_on_date,
            "status": "success"
        }

    def _get_official_aum_snapshot(self, scheme_name: str, fund_house: str, category: str) -> Optional[AumSnapshot]:
        """Tries various sources for official AUM in order of specificity."""
        cache_key = (
            self._normalize_cache_key(scheme_name),
            self._normalize_cache_key(fund_house),
            self._normalize_cache_key(category),
        )
        if cache_key in self._aum_snapshot_cache:
            return self._aum_snapshot_cache[cache_key]

        snap = None
        # 1. DSP specific AMC parser
        if "dsp" in (fund_house or "").lower() or (scheme_name or "").lower().startswith("dsp "):
            snap = self._get_dsp_scheme_aum_snapshot(scheme_name)
            if snap:
                self._aum_snapshot_cache[cache_key] = snap
                return snap

        # 2. AMFI scheme-level RSS
        if fund_house:
            snap = self._get_amfi_scheme_aum_snapshot(scheme_name, fund_house)
            if snap:
                self._aum_snapshot_cache[cache_key] = snap
                return snap

        # 3. AMFI category-level monthly report
        if category:
            snap = self._get_amfi_monthly_aum_snapshot(category)
            if snap:
                self._aum_snapshot_cache[cache_key] = snap
                return snap

        self._aum_snapshot_cache[cache_key] = None
        return None

    def _get_dsp_scheme_aum_snapshot(self, scheme_name: str) -> Optional[AumSnapshot]:
        try:
            scheme_base = self._normalize_cache_key((scheme_name or "").split(" - ")[0])
            if not scheme_base: return None

            if self._dsp_landing_cache is None:
                self._dsp_landing_cache = requests.post(
                    "https://www.dspim.com/fc-api?type=landing-page",
                    timeout=10,
                ).json()
            landing = self._dsp_landing_cache

            candidates = []
            for _, bucket in landing.items():
                if not isinstance(bucket, dict): continue
                for _, entry in bucket.items():
                    if not isinstance(entry, dict): continue
                    nm = entry.get("scheme_name", "")
                    nm_norm = self._normalize_cache_key(nm)
                    if scheme_base in nm_norm or nm_norm in scheme_base:
                        candidates.append(entry)

            if not candidates: return None
            candidates.sort(key=lambda e: abs(len(" ".join(e.get("scheme_name", "").lower().split())) - len(scheme_base)))
            chosen = candidates[0]
            scheme_url = chosen.get("scheme_url", "")
            if not scheme_url: return None

            if scheme_url not in self._dsp_scheme_page_cache:
                self._dsp_scheme_page_cache[scheme_url] = requests.get(
                    f"https://www.dspim.com{scheme_url}",
                    timeout=10,
                    headers={"User-Agent": "Mozilla/5.0"},
                ).text
            html_doc = self._dsp_scheme_page_cache[scheme_url]
            aum_match = re.search(r"font-weight-semibold\">\s*([0-9,]+(?:\.[0-9]+)?)\s*crores", html_doc, flags=re.I)
            if not aum_match: return None
            as_on_match = re.search(r"as of\s+([A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})", html_doc, flags=re.I)

            return AumSnapshot(
                aum_crore=float(aum_match.group(1).replace(",", "")),
                source="amc_factsheet_dsp",
                scope="scheme",
                as_on_date=as_on_match.group(1).strip() if as_on_match else None,
                matched_title=chosen.get("scheme_name")
            )
        except: return None

    def _get_amfi_scheme_aum_snapshot(self, scheme_name: str, fund_house: str) -> Optional[AumSnapshot]:
        try:
            # Partial port of RSS logic
            mf_id = self._resolve_mf_id(fund_house)
            if not mf_id: return None
            
            if mf_id not in self._amfi_rss_cache:
                url = f"https://portal.amfiindia.com/RssNAV.aspx?swise=y&mf={mf_id}"
                self._amfi_rss_cache[mf_id] = requests.get(url, timeout=10).text
            xml = self._amfi_rss_cache[mf_id]
            items = re.findall(r"<item>(.*?)</item>", xml, flags=re.S | re.I)
            
            target_norm = self._normalize_cache_key(scheme_name)
            for item in items:
                t_match = re.search(r"<title>(.*?)</title>", item, flags=re.S | re.I)
                if not t_match: continue
                title = html.unescape(t_match.group(1)).strip()
                title_norm = self._normalize_cache_key(title)
                
                if title_norm == target_norm or target_norm in title_norm:
                    v_match = re.search(r"Average AUM\(Rs\. in Lacs\)\s*</b></td>\s*<td[^>]*>\s*([0-9,]+(?:\.[0-9]+)?)", item, flags=re.I)
                    if v_match:
                        lacs = float(v_match.group(1).replace(",", ""))
                        p_match = re.search(r"AAUM for the quarter\s*</b></td>\s*<td[^>]*>\s*([^<]+)", item, flags=re.I)
                        return AumSnapshot(
                            aum_crore=lacs / 100.0,
                            source="amfi_rss_swise",
                            scope="scheme",
                            as_on_date=p_match.group(1).strip() if p_match else None,
                            matched_title=title
                        )
            return None
        except: return None

    def _get_amfi_monthly_aum_snapshot(self, category: str) -> Optional[AumSnapshot]:
        try:
            if self._amfi_monthly_category_aum_cache is None:
                url_meta = self._latest_amfi_monthly_report_url()
                if not url_meta:
                    self._amfi_monthly_category_aum_cache = {}
                    return None

                url, period = url_meta
                resp = requests.get(url, timeout=10)
                import io
                import pandas as pd

                raw = pd.read_excel(io.BytesIO(resp.content))

                header_idx = None
                for idx, row in raw.iterrows():
                    if any("Scheme Name" in str(v) for v in row.values) and any("Net Assets Under Management" in str(v) for v in row.values):
                        header_idx = idx
                        break
                if header_idx is None:
                    self._amfi_monthly_category_aum_cache = {}
                    return None

                raw.columns = raw.iloc[header_idx]
                df = raw.iloc[header_idx + 1:].copy()
                cat_col = next((c for c in df.columns if "Scheme Name" in str(c)), None)
                net_col = next((c for c in df.columns if "Net Assets Under Management as on" in str(c)), None)

                if not cat_col or not net_col:
                    self._amfi_monthly_category_aum_cache = {}
                    return None

                category_cache = {}
                for _, row in df.iterrows():
                    cat_name = str(row[cat_col]).strip()
                    if not cat_name:
                        continue
                    val = pd.to_numeric(row[net_col], errors='coerce')
                    if pd.notnull(val):
                        category_cache[self._normalize_cache_key(cat_name)] = AumSnapshot(
                            aum_crore=float(val),
                            source="amfi_monthly_report",
                            scope="category",
                            as_on_date=period,
                            matched_category=cat_name,
                        )
                self._amfi_monthly_category_aum_cache = category_cache

            cat_target = self._normalize_cache_key(category)
            for cached_name, snapshot in self._amfi_monthly_category_aum_cache.items():
                if cat_target in cached_name or cached_name in cat_target:
                    return snapshot
            return None
        except: return None

    def _resolve_mf_id(self, fund_house: str) -> Optional[str]:
        try:
            target = self._normalize_cache_key(fund_house)
            if target in self._mf_id_cache:
                return self._mf_id_cache[target]

            page = requests.get("https://www.amfiindia.com/online-center/download-factsheets", timeout=10).text
            pattern = r'\\\"mf_id\\\":\\\"(\d+)\\\",\\\"mf_name\\\":\\\"([^\\\"]+)\\\"'
            pairs = re.findall(pattern, page)
            for mf_id, mf_name in pairs:
                if target in self._normalize_cache_key(mf_name):
                    self._mf_id_cache[target] = mf_id
                    return mf_id
            self._mf_id_cache[target] = None
            return None
        except: return None

    def _latest_amfi_monthly_report_url(self) -> Optional[Tuple[str, str]]:
        if self._amfi_monthly_report_url_cache is not None:
            return self._amfi_monthly_report_url_cache

        now = datetime.now()
        months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
        for i in range(12):
            target = now - timedelta(days=i*30)
            mcode = months[target.month - 2] # Usually repo is for previous month
            year = target.year
            url = f"https://portal.amfiindia.com/spages/am{mcode}{year}repo.xls"
            try:
                if requests.head(url, timeout=5).status_code == 200:
                    self._amfi_monthly_report_url_cache = (url, f"{calendar.month_name[target.month-1]} {year}")
                    return self._amfi_monthly_report_url_cache
            except: continue
        return None

    def _parse_flexible_date(self, date_str: str) -> Optional[date]:
        if not date_str: return None
        try:
            # Try MM-YYYY
            return datetime.strptime(date_str, "%B %Y").date()
        except:
            try: return datetime.strptime(date_str, "%d-%b-%Y").date()
            except: return None

    def _find_closest_index(self, dates: List[date], target: date) -> Optional[int]:
        idx = None
        for i, d in enumerate(dates):
            if d <= target: idx = i
            else: break
        return idx
