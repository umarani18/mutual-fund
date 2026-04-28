import boto3
import os
from decimal import Decimal
from collections import Counter
from datetime import datetime

os.environ["AWS_PROFILE"] = "finchat-user"

def check_updates():
    region = os.getenv("AWS_REGION", "ap-south-1")
    table_name = os.getenv("AMFI_TABLE_NAME", "mfAmfiNav")
    
    dynamodb = boto3.resource('dynamodb', region_name=region)
    table = dynamodb.Table(table_name)
    
    print("\n" + "="*80)
    print(f"  FUND UPDATE STATUS CHECK: {table_name}")
    print("="*80)
    
    print("Scanning database (this may take a moment)...")
    
    has_updated = 0
    no_updated = 0
    has_return_1y = 0
    no_return_1y = 0
    total = 0
    dates = []
    
    scan_params = {
        "ProjectionExpression": "scheme_code, updated_at, return_1y, fetched_at, fetched_at_date"
    }
    
    response = table.scan(**scan_params)
    items = response.get('Items', [])
    
    while True:
        for item in items:
            total += 1
            ua = item.get('updated_at')
            r1y = item.get('return_1y')
            
            if ua:
                has_updated += 1
                date_part = ua[:10] if len(ua) >= 10 else ua
                dates.append(date_part)
            else:
                no_updated += 1
            
            if r1y is not None:
                has_return_1y += 1
            else:
                no_return_1y += 1
        
        if 'LastEvaluatedKey' not in response:
            break
        response = table.scan(**scan_params, ExclusiveStartKey=response['LastEvaluatedKey'])
        items = response.get('Items', [])
    
    print(f"\n  TOTAL FUNDS: {total:,}")
    print(f"\n--- Deep Metrics Sync (updated_at) ---")
    print(f"  Has updated_at:     {has_updated:,} ({has_updated/total*100:.1f}%)" if total else "")
    print(f"  Missing updated_at: {no_updated:,} ({no_updated/total*100:.1f}%)" if total else "")
    
    print(f"\n--- Return 1Y Data ---")
    print(f"  Has return_1y:      {has_return_1y:,} ({has_return_1y/total*100:.1f}%)" if total else "")
    print(f"  Missing return_1y:  {no_return_1y:,} ({no_return_1y/total*100:.1f}%)" if total else "")
    
    if dates:
        date_counts = Counter(dates)
        print(f"\n--- Last Updated Distribution (by date) ---")
        for d in sorted(date_counts.keys(), reverse=True)[:15]:
            bar = "#" * min(date_counts[d] // 10, 50)
            print(f"  {d}: {date_counts[d]:>6,} funds  {bar}")
        
        print(f"\n  Most recent update: {max(dates)}")
        print(f"  Oldest update:      {min(dates)}")
    
    # Fetched at date distribution
    print(f"\n--- NAV Fetched Date (fetched_at_date) ---")
    response2 = table.scan(ProjectionExpression="fetched_at_date", Limit=100)
    fetched_dates = [item.get('fetched_at_date', 'N/A') for item in response2.get('Items', [])]
    fd_counts = Counter(fetched_dates)
    for d in sorted(fd_counts.keys(), reverse=True)[:5]:
        print(f"  {d}: {fd_counts[d]} funds (sampled)")

    print("\n" + "="*80)

if __name__ == "__main__":
    check_updates()
