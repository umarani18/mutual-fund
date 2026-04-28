import asyncio
import logging
import os
import boto3
from services.amfi_service import AmfiService
from utils.logger import setup_logger

# Setup logging
setup_logger()
logger = logging.getLogger(__name__)

async def full_sync():
    """
    Utility script to precompute all fund metrics and persist category benchmarks.
    """
    print("\n" + "="*80)
    print("🚀 DB UPDATE ENGINE: FULL METRIC & BENCHMARK SYNC")
    print("="*80)
    
    amfi_service = AmfiService()
    
    # 1. Fetch ALL scheme codes
    print("🔍 Scanning database for all funds...")
    try:
        response = amfi_service.table.scan(ProjectionExpression="scheme_code")
        items = response.get('Items', [])
        while 'LastEvaluatedKey' in response:
            response = amfi_service.table.scan(
                ProjectionExpression="scheme_code",
                ExclusiveStartKey=response['LastEvaluatedKey']
            )
            items.extend(response.get('Items', []))

        if not items:
            print("❌ No funds found in DynamoDB.")
            return
        
        scheme_codes = [f['scheme_code'] for f in items]
        total_funds = len(scheme_codes)
        print(f"📦 Found {total_funds} schemes. Starting compute phase...")
        
        # 2. Process metrics in chunks
        chunk_size = 50 
        total_processed = 0
        
        # For demonstration, we'll sync the first 200 funds if it's a test run
        # but let's just go with all as requested.
        for i in range(0, total_funds, chunk_size):
            chunk = scheme_codes[i:i + chunk_size]
            print(f"\n⚙️ Batch {i//chunk_size + 1}: Syncing {len(chunk)} funds...")
            
            # This fetches history from MFAPI and computes everything
            amfi_service.sync_metrics_for_funds(chunk)
            
            total_processed += len(chunk)
            progress = (total_processed / total_funds) * 100
            print(f"✅ Progress: {total_processed}/{total_funds} ({progress:.1f}%)")
            
            # Short break between batches
            await asyncio.sleep(0.5)

        # 3. Sync Category Averages
        print("\n" + "="*80)
        print("📊 PHASE 2: COMPUTING CATEGORY BENCHMARKS")
        print("="*80)
        updated_avg = amfi_service.sync_category_averages_to_funds()
        print(f"✅ Successfully persisted category benchmarks for {updated_avg} funds.")

    except Exception as e:
        print(f"❌ Critical Sync Error: {e}")
        import traceback
        traceback.print_exc()
        return

    print("\n" + "="*80)
    print(f"🎉 MISSION COMPLETE! Database is now optimized for Fast Read.")
    print("="*80)

if __name__ == "__main__":
    asyncio.run(full_sync())
