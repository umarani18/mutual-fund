import requests
import pandas as pd
import os
import boto3
from datetime import datetime
from botocore.exceptions import ClientError
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class AmfiAumScraper:
    def __init__(self, region=None, table_name="mfAmfiNav"):
        self.region = region or os.getenv("AWS_REGION", "ap-south-1")
        self.table_name = table_name
        
        # Handle AWS Session
        profile = os.getenv("AWS_PROFILE")
        if profile:
            session = boto3.Session(profile_name=profile)
            self.dynamodb = session.resource('dynamodb', region_name=self.region)
        else:
            self.dynamodb = boto3.resource('dynamodb', region_name=self.region)
            
        self.table = self.dynamodb.Table(self.table_name)

    def get_latest_available_data(self):
        """Tries to find the latest available AMFI report by looking back up to 3 months."""
        months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
        now = datetime.now()
        
        for i in range(1, 4): # Try 1, 2, 3 months back
            target_date = now - pd.DateOffset(months=i)
            month_str = months[target_date.month - 1]
            year = target_date.year
            url = f"https://portal.amfiindia.com/spages/am{month_str}{year}repo.xls"
            
            try:
                logger.info(f"Checking: {url}")
                resp = requests.head(url, timeout=10)
                if resp.status_code == 200:
                    return url
            except:
                continue
        
        # Fallback to a known previous one if all else fails
        return "https://portal.amfiindia.com/spages/amjan2026repo.xls"

    def download_and_parse(self):
        """Downloads the AMFI Excel (HTML format) and parses it."""
        output_xlsx = os.path.join(os.path.dirname(__file__), "AMFI_Monthly_AUM.xlsx")
        url = self.get_latest_available_data()
        logger.info(f"Downloading AUM data from: {url}")
        
        try:
            resp = requests.get(url, timeout=30)
            resp.raise_for_status()
            
            temp_file = os.path.join(os.path.dirname(__file__), "temp_amfi.xls")
            with open(temp_file, "wb") as f:
                f.write(resp.content)
            
            # Try read_excel first (in case it's a real BIFF/Excel file)
            # Then fallback to read_html
            try:
                # Using engine='xlrd' for legacy .xls if needed
                df = pd.read_excel(temp_file)
                logger.info("Parsed using read_excel")
            except Exception as e:
                logger.warning(f"read_excel failed: {e}. Trying read_html...")
                try:
                    dfs = pd.read_html(temp_file)
                    df = dfs[0]
                    logger.info("Parsed using read_html")
                except Exception as e2:
                    logger.error(f"Both read_excel and read_html failed: {e2}")
                    return None
            if os.path.exists(temp_file):
                os.remove(temp_file)
            
            print(f"File downloaded. Shape: {df.shape}")
            
            # Data Cleaning:
            # The file has title rows. We need to find the actual header row.
            header_row_idx = 0
            for idx, row in df.iterrows():
                if row.astype(str).str.contains('Scheme Name', case=False).any():
                    header_row_idx = idx
                    break
            
            df.columns = df.iloc[header_row_idx]
            df = df.iloc[header_row_idx + 1:]
            
            # Find the Category column (often labeled 'Scheme Name' in these reports)
            cat_col = next((c for c in df.columns if 'Scheme Name' in str(c)), None)
            
            # Identify AUM columns
            aum_col = next((c for c in df.columns if 'Net Assets Under Management' in str(c) and 'INR in crore' in str(c)), None)
            avg_aum_col = next((c for c in df.columns if 'Average Net Assets Under Management' in str(c) and 'INR in crore' in str(c)), None)
            
            if not cat_col or not aum_col:
                logger.error(f"Could not find required columns. Available: {df.columns.tolist()}")
                return None

            # Simplified DF
            result_df = df[[cat_col, aum_col, avg_aum_col]].copy()
            result_df.columns = ['Category', 'Net_AUM_Cr', 'Avg_AUM_Cr']
            
            # Remove NaN categories and sub-totals (usually have "Sub Total" or "Total")
            result_df = result_df[result_df['Category'].notna()]
            result_df = result_df[~result_df['Category'].str.contains('Sub Total|Total|Open ended|Close ended', case=False, na=False)]
            
            # Strip whitespace
            result_df['Category'] = result_df['Category'].str.strip()
            
            # Save to Excel
            result_df.to_excel(output_xlsx, index=False)
            logger.info(f"Successfully saved AUM data to {output_xlsx}")
            return result_df

        except Exception as e:
            logger.error(f"Error downloading or parsing AMFI data: {e}")
            return None

    def map_scheme_to_aum(self, search_term):
        """Finds a scheme in DynamoDB, gets its category, and looks up AUM."""
        try:
            # 1. Search DynamoDB for the scheme
            items = []
            
            # If search term is numeric, try exact scheme_code lookup
            if search_term.isdigit():
                logger.info(f"Looking up exact scheme_code: {search_term}")
                response = self.table.get_item(Key={'scheme_code': str(search_term)})
                if 'Item' in response:
                    items = [response['Item']]
            
            # Fallback to name search if no exact match or not numeric
            if not items:
                from boto3.dynamodb.conditions import Attr
                logger.info(f"Searching for scheme name contains: {search_term}")
                response = self.table.scan(
                    FilterExpression=Attr('scheme_name').contains(search_term),
                    Limit=5
                )
                items = response.get('Items', [])
            
            if not items:
                print(f"No scheme found for '{search_term}' in DynamoDB.")
                return
            
            # Load the Excel data for lookup
            xlsx_path = os.path.join(os.path.dirname(__file__), "AMFI_Monthly_AUM.xlsx")
            if not os.path.exists(xlsx_path):
                print("AUM Excel file missing. Please run download first.")
                return
                
            aum_df = pd.read_excel(xlsx_path)
            
            print("\n" + "="*50)
            print(f"Found {len(items)} matching schemes in DynamoDB:")
            for item in items:
                name = item.get('scheme_name')
                category = item.get('category', 'Unknown')
                
                # Match DynamoDB Category to AMFI Report Category
                # AMFI Categories in report: "Large Cap Fund", "Multi Cap Fund", etc.
                # DynamoDB Categories: Usually match these.
                
                logger.info(f"Looking up AUM for category: '{category}'")
                aum_match = aum_df[aum_df['Category'].str.contains(category, case=False, na=False)]
                
                print(f"\nScheme: {name}")
                print(f"Category: {category}")
                
                if not aum_match.empty:
                    # Filter out NaN rows if any
                    valid_match = aum_match[aum_match['Net_AUM_Cr'].notna()]
                    if not valid_match.empty:
                        net_aum = valid_match.iloc[0]['Net_AUM_Cr']
                        avg_aum = valid_match.iloc[0]['Avg_AUM_Cr']
                        print(f"Category Net AUM: ₹{net_aum} Crore")
                        print(f"Category Avg AUM: ₹{avg_aum} Crore")
                    else:
                        print(f"Match found for '{category}' but AUM values are NaN in the report.")
                else:
                    logger.warning(f"No match found for '{category}' in AMFI categories: {aum_df['Category'].tolist()}")
                    print("AUM data not found for this category in the monthly report.")
            print("="*50 + "\n")

        except Exception as e:
            logger.error(f"Mapping failed: {e}")

    def preview_data(self):
        """Prints the first 20 rows of the processed Excel file for verification."""
        xlsx_path = os.path.join(os.path.dirname(__file__), "AMFI_Monthly_AUM.xlsx")
        if not os.path.exists(xlsx_path):
            print("AUM Excel file missing. Please run --download first.")
            return
            
        df = pd.read_excel(xlsx_path)
        print("\n--- Processed AUM Data Preview (Top 20 Categories) ---")
        print(df.head(20).to_string(index=False))
        print("------------------------------------------------------\n")

    def bulk_map_all_schemes(self, dry_run=False):
        """Iterates through all schemes in DynamoDB and updates AUM based on category."""
        if dry_run:
            print("\n>>> DRY RUN MODE: No updates will be written to DynamoDB <<<\n")
        
        if not os.path.exists(os.path.join(os.path.dirname(__file__), "AMFI_Monthly_AUM.xlsx")):
            logger.error("AUM Excel missing. Run --download first.")
            return

        aum_df = pd.read_excel(os.path.join(os.path.dirname(__file__), "AMFI_Monthly_AUM.xlsx"))
        
        # Create a mapping dict for fast lookup
        aum_map = {row['Category'].lower(): row['Net_AUM_Cr'] for _, row in aum_df.iterrows()}

        logger.info("Starting bulk AUM mapping (Scanning DynamoDB)...")
        count = 0
        updated = 0
        
        # We use scan with pagination
        scan_kwargs = {}
        while True:
            response = self.table.scan(**scan_kwargs)
            for item in response.get('Items', []):
                count += 1
                category = item.get('category', '').lower()
                
                # Find best matching category AUM
                aum_val = None
                for cat_key, val in aum_map.items():
                    if cat_key in category or category in cat_key:
                        aum_val = val
                        break
                
                if aum_val:
                    if dry_run:
                        if updated < 10: # Only print first 10 for preview
                            print(f"[DRY RUN] Would update: {item.get('scheme_name')} -> AUM: {aum_val}")
                        updated += 1
                    else:
                        try:
                            from decimal import Decimal
                            self.table.update_item(
                                Key={'scheme_code': item['scheme_code']},
                                UpdateExpression="SET aum = :val, aum_updated_at = :now",
                                ExpressionAttributeValues={
                                    ':val': Decimal(str(aum_val)),
                                    ':now': datetime.utcnow().isoformat()
                                }
                            )
                            updated += 1
                        except Exception as e:
                            logger.error(f"Update failed for {item['scheme_code']}: {e}")
                
                if count % 100 == 0:
                    mode = "Scanned" if dry_run else "Updated"
                    logger.info(f"Processed {count} schemes, {mode} {updated}...")

            if 'LastEvaluatedKey' not in response:
                break
            scan_kwargs['ExclusiveStartKey'] = response['LastEvaluatedKey']

        final_msg = "Dry run complete" if dry_run else "Bulk mapping complete"
        logger.info(f"{final_msg}. Total: {count}, Matches: {updated}")

if __name__ == "__main__":
    import sys
    
    scraper = AmfiAumScraper()
    
    if len(sys.argv) == 1:
        print("\nUsage:")
        print("  python download_amfi_aum.py --download      (Download latest AUM)")
        print("  python download_amfi_aum.py --preview       (Show scraped data from Excel)")
        print("  python download_amfi_aum.py --dry-run       (Test mapping without updating DB)")
        print("  python download_amfi_aum.py --bulk          (Map AUM to ALL schemes in DynamoDB)")
        print("  python download_amfi_aum.py \"SBI Bluecap\"  (Search single scheme AUM)")
        sys.exit(0)

    # Check command line args
    arg = sys.argv[1]
    if arg == "--download":
        scraper.download_and_parse()
    elif arg == "--preview":
        scraper.preview_data()
    elif arg == "--dry-run":
        scraper.bulk_map_all_schemes(dry_run=True)
    elif arg == "--bulk":
        scraper.bulk_map_all_schemes(dry_run=False)
    else:
        scraper.map_scheme_to_aum(arg)
