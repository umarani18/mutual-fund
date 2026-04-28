"""
Lambda handler for daily AMFI data sync
Triggered by EventBridge rule
"""
import os
import boto3
import requests
import logging
from datetime import date, datetime
from decimal import Decimal

logger = logging.getLogger()
logger.setLevel(logging.INFO)

AMFI_URL = "https://www.amfiindia.com/spages/NAVAll.txt"
TABLE_NAME = os.getenv("AMFI_TABLE_NAME", "mfAmfiNav")
REGION = os.getenv("AWS_REGION", "ap-south-1")

def handler(event, context):
    """EventBridge triggered handler for daily AMFI sync"""
    logger.info("Starting daily AMFI data sync...")
    
    try:
        # Fetch AMFI data
        response = requests.get(AMFI_URL, timeout=30)
        response.raise_for_status()
        
        items = parse_amfi_data(response.text)
        logger.info(f"Parsed {len(items)} items from AMFI")
        
        # Upload to DynamoDB
        dynamodb = boto3.resource('dynamodb', region_name=REGION)
        table = dynamodb.Table(TABLE_NAME)
        
        today_str = date.today().isoformat()
        fetched_at = datetime.utcnow().isoformat()
        
        with table.batch_writer() as batch:
            for item in items:
                data = {
                    "scheme_code": str(item["scheme_code"]),
                    "nav_date": item["nav_date"],
                    "scheme_name": item["scheme_name"],
                    "category": extract_category(item["scheme_name"]),
                    "scheme_type": "Open Ended" if "Open" in item["scheme_name"] else "Close Ended",
                    "amc_name": item["amc_name"],
                    "isin_growth": item.get("isin_growth"),
                    "isin_div_reinvest": item.get("isin_div_reinvest"),
                    "nav": item["nav"],
                    "fetched_at_date": today_str,
                    "fetched_at": fetched_at
                }
                batch.put_item(Item=data)
        
        logger.info(f"Successfully synced {len(items)} items to DynamoDB")
        
        return {
            'statusCode': 200,
            'body': f'Successfully synced {len(items)} items'
        }
        
    except Exception as e:
        logger.error(f"Error during AMFI sync: {e}")
        return {
            'statusCode': 500,
            'body': f'Error: {str(e)}'
        }

def parse_amfi_data(text):
    """Parse AMFI NAV text file"""
    items = []
    current_amc = None
    
    for line in text.split('\n'):
        line = line.strip()
        if not line:
            continue
            
        parts = line.split(';')
        
        if len(parts) == 1:
            current_amc = parts[0]
        elif len(parts) >= 6 and current_amc:
            try:
                items.append({
                    "scheme_code": parts[0],
                    "isin_div_reinvest": parts[1] or None,
                    "isin_growth": parts[2] or None,
                    "scheme_name": parts[3],
                    "nav": Decimal(str(parts[4])) if parts[4] else Decimal('0'),
                    "nav_date": parts[5],
                    "amc_name": current_amc
                })
            except (ValueError, IndexError):
                continue
    
    return items

def extract_category(scheme_name):
    """Extract category from scheme name"""
    name_lower = scheme_name.lower()
    
    if 'equity' in name_lower or 'large cap' in name_lower or 'mid cap' in name_lower or 'small cap' in name_lower:
        return 'Equity'
    elif 'debt' in name_lower or 'bond' in name_lower or 'gilt' in name_lower:
        return 'Debt'
    elif 'hybrid' in name_lower or 'balanced' in name_lower:
        return 'Hybrid'
    elif 'liquid' in name_lower or 'money market' in name_lower:
        return 'Liquid'
    elif 'index' in name_lower or 'etf' in name_lower:
        return 'Index'
    else:
        return 'Other'
