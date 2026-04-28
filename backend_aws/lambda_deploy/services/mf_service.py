"""Services for mutual fund operations"""

import logging
from typing import List, Optional, Dict, Any
import os
from dotenv import load_dotenv
import httpx

load_dotenv()

logger = logging.getLogger(__name__)


class MutualFundService:
    """Service to fetch mutual fund data from MFAPI"""
    
    BASE_URL = os.getenv("MFAPI_BASE_URL", "https://api.mfapi.in")
    TIMEOUT = int(os.getenv("MFAPI_TIMEOUT", 30))
    
    # Categories mapping
    CATEGORIES = {
        "equity": "Equity Funds",
        "debt": "Debt Funds",
        "hybrid": "Hybrid Funds",
        "liquid": "Liquid Funds",
        "money-market": "Money Market Funds",
        "gilt": "Gilt Funds",
        "balanced": "Balanced Funds"
    }
    
    def __init__(self):
        """Initialize the service"""
        self.client = None
        self._cache = {}
        self._cache_time = 0
        self._CACHE_DURATION = 3600  # 1 hour in seconds
        
    async def _get_client(self):
        """Get or create httpx async client with robust settings"""
        if self.client is None or self.client.is_closed:
            self.client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.TIMEOUT, connect=10.0), 
                verify=False, 
                follow_redirects=True,
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5)
            )
        return self.client
    
    async def close(self):
        """Close the client"""
        if self.client:
            await self.client.aclose()
    
    async def get_mutual_funds(self, category: Optional[str] = None, limit: int = 10) -> List[Dict]:
        """Fetch list of mutual funds with caching"""
        import time
        now = time.time()
        
        # Check cache
        if "all_funds" in self._cache and (now - self._cache_time) < self._CACHE_DURATION:
            logger.info("Using cached mutual fund database")
            data = self._cache["all_funds"]
        else:
            data = None
            max_retries = 2
            for attempt in range(max_retries):
                try:
                    client = await self._get_client()
                    logger.info(f"Fetching fresh mutual fund database (Attempt {attempt+1}) from {self.BASE_URL}/mf ...")
                    
                    url = f"{self.BASE_URL}/mf"
                    response = await client.get(url)
                    
                    if response.status_code == 200:
                        data = response.json()
                        self._cache["all_funds"] = data
                        self._cache_time = now
                        logger.info(f"Successfully fetched {len(data)} funds")
                        break
                    elif response.status_code in [503, 504, 429]:
                        logger.warning(f"External API busy ({response.status_code}). Retrying...")
                        await asyncio.sleep(1)
                    else:
                        logger.error(f"Error fetching funds: {response.status_code}")
                        break
                except Exception as e:
                    logger.error(f"Exception during fetch (Attempt {attempt+1}): {str(e)}")
                    if attempt == max_retries - 1:
                        logger.error("All retries failed for fetching mutual funds")
                    await asyncio.sleep(1)
            
            # Fallback data if still None
            if data is None:
                logger.warning("Using hardcoded fallback fund data due to external API failure")
                data = self._get_fallback_data()

        funds = []
        # MFAPI returns a list of funds with schemeCode, schemeName, etc.
        if isinstance(data, list):
            logger.info(f"Processing {len(data)} total funds")
            
            for fund_data in data:
                fund = {
                    "code": fund_data.get('schemeCode', 'N/A'),
                    "name": fund_data.get('schemeName', 'N/A'),
                    "category": self._extract_category(fund_data.get('schemeName', '')),
                    "isin_growth": fund_data.get('isinGrowth'),
                    "isin_div": fund_data.get('isinDivReinvestment')
                }
                
                # If no category filter, add all funds; otherwise filter by category
                if category is None:
                    funds.append(fund)
                elif fund.get('category', '').lower() == category.lower():
                    funds.append(fund)
                
                if len(funds) >= limit:
                    break
        
        # Log what we got
        categories_found = {}
        for f in funds:
            cat = f.get('category', 'Unknown')
            categories_found[cat] = categories_found.get(cat, 0) + 1
        logger.info(f"Fetched {len(funds)} funds. Categories: {categories_found}")
        
        return funds[:limit]
    
    def _extract_category(self, scheme_name: str) -> str:
        """Extract category from scheme name with high precision"""
        name_lower = scheme_name.lower()
        
        if any(x in name_lower for x in ['liquid', 'money market', 'overnight', 'treasury', 'cash']):
            return 'Liquid'
        elif any(x in name_lower for x in ['gilt', 'government']):
            return 'Gilt'
        elif any(x in name_lower for x in ['hybrid', 'balanced', 'arbitrage', 'monthly income']):
            return 'Hybrid'
        elif any(x in name_lower for x in ['debt', 'income', 'bond', 'fixed', 'duration', 'credit']):
            return 'Debt'
        elif any(x in name_lower for x in ['elss', 'tax saver']):
            return 'ELSS'
        elif any(x in name_lower for x in ['index', 'etf']):
            return 'Index'
        else:
            return 'Equity'  # Default to equity if category unclear
    
    async def get_fund_details(self, fund_code: str) -> Dict:
        """Get detailed information about a specific fund"""
        try:
            client = await self._get_client()
            
            # MFAPI endpoint for specific fund details
            url = f"{self.BASE_URL}/mf/{fund_code}"
            
            response = await client.get(url)
            if response.status_code == 200:
                return response.json()
            else:
                logger.warning(f"Could not fetch fund details for {fund_code}: {response.status_code}")
                return {}
                    
        except Exception as e:
            logger.warning(f"Error in get_fund_details: {str(e)}")
            return {}
    
    async def get_categories(self) -> Dict[str, str]:
        """Get available fund categories"""
        return self.CATEGORIES
    
    async def search_funds(self, query: str) -> List[Dict]:
        """Search for funds based on name or category"""
        try:
            all_funds = await self.get_mutual_funds(limit=1000)
            
            query_lower = query.lower()
            results = [
                fund for fund in all_funds
                if query_lower in fund.get('name', '').lower() or 
                   query_lower in fund.get('category', '').lower()
            ]
            
            return results[:10]
            
        except Exception as e:
            logger.error(f"Error in search_funds: {str(e)}")
            return []
    
    async def get_funds_by_category(self, category: str) -> List[Dict]:
        """Get all funds in a specific category"""
        return await self.get_mutual_funds(category=category, limit=50)

    def _get_fallback_data(self) -> List[Dict]:
        """Provides a small set of sample funds when the external API is down"""
        return [
            {"schemeCode": "100033", "schemeName": "Aditya Birla Sun Life Equity Fund - Growth"},
            {"schemeCode": "100034", "schemeName": "Aditya Birla Sun Life Tax Relief 96-Growth"},
            {"schemeCode": "118989", "schemeName": "HDFC Hybrid Equity Fund - Growth"},
            {"schemeCode": "102885", "schemeName": "SBI Bluechip Fund - Growth"},
            {"schemeCode": "100522", "schemeName": "ICICI Prudential Liquid Fund - Growth"},
            {"schemeCode": "119062", "schemeName": "Nippon India Small Cap Fund - Growth"},
            {"schemeCode": "120503", "schemeName": "Axis Bluechip Fund - Growth"},
            {"schemeCode": "148613", "schemeName": "Mirae Asset Large Cap Fund - Growth"},
            {"schemeCode": "118778", "schemeName": "Canara Robeco Bluechip Equity Fund - Growth"},
            {"schemeCode": "103175", "schemeName": "Franklin India Prima Fund - Growth"}
        ]
