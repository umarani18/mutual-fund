import boto3
import os
from dotenv import load_dotenv
from decimal import Decimal
import json

load_dotenv()
# Removed hardcoded profile to use default credentials

def decimal_default(obj):
    if isinstance(obj, Decimal):
        return float(obj)
    raise TypeError

def check_db():
    region = os.getenv("AWS_REGION", "ap-south-1")
    table_name = os.getenv("AMFI_TABLE_NAME", "mfAmfiNav")
    
    dynamodb = boto3.resource('dynamodb', region_name=region)
    table = dynamodb.Table(table_name)
    
    print("\n" + "="*80)
    print(f"📊 DATABASE SUMMARY: {table_name}")
    print("="*80)
    
    # 1. Get total count (using Scan with Select='COUNT' for accuracy)
    print("🔢 Counting total rows (this may take a few seconds)...")
    count = 0
    response = table.scan(Select='COUNT')
    count += response['Count']
    while 'LastEvaluatedKey' in response:
        response = table.scan(Select='COUNT', ExclusiveStartKey=response['LastEvaluatedKey'])
        count += response['Count']
    
    print(f"✅ Total Rows: {count:,}")
    
    # 2. Identify all unique columns (Sample 10 items)
    print("\n🔎 Identifying columns (sampling 10 records)...")
    response = table.scan(Limit=10)
    items = response.get('Items', [])
    
    all_keys = set()
    for item in items:
        all_keys.update(item.keys())
    
    print("\n📋 List of Columns (Keys):")
    for key in sorted(list(all_keys)):
        print(f" - {key}")

    # 3. Show a detailed sample
    if items:
        print("\n📄 Detailed Sample (First Item):")
        print(json.dumps(items[0], indent=2, default=decimal_default))

if __name__ == "__main__":
    check_db()
