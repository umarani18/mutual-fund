# Implementation Plan: Rule 8 (AUM Eligibility Filter)

This document outlines the technical strategy for activating **Rule 8 (MF_MIN_AUM_THRESHOLD_FILTER)**. Currently, the logic exists in the codebase, but the data is missing from the database.

## 1. The Challenge (Data Gap)
- **Current Source**: `NAVAll.txt` from AMFI (Daily). Contains NAV only.
- **Missing Data**: **AUM (Assets Under Management)** in Crores.
- **Requirement**: AUM is disclosed monthly/quarterly by AMFI and is not part of the daily NAV feed.

---

## 2. Proposed Architecture: "The Data Join"

To implement this, we must perform an **Out-of-Band Sync** that enriches the existing `mfAmfiNav` table with AUM data from a secondary source.

### Phase A: Data Acquisition
Identify a source for monthly Average AUM (AAUM).
- **Source**: AMFI India - [Average AUM Reports](https://www.amfiindia.com/research-information/aum-data/average-aum)
- **Format**: Excel/CSV (requires a one-time monthly parser).

### Phase B: Backend Service Update (`amfi_service.py`)
Add a new method to `AmfiService` to handle AUM enrichment.

```python
def enrich_with_aum(self, aum_data_map: Dict[str, float]):
    """
    Args:
        aum_data_map: A dictionary mapping scheme_code to AUM (in Crores).
    """
    logger.info(f"Enriching {len(aum_data_map)} funds with AUM data...")
    for code, aum in aum_data_map.items():
        try:
            self.table.update_item(
                Key={'scheme_code': str(code)},
                UpdateExpression="SET aum = :val, aum_updated_at = :ts",
                ExpressionAttributeValues={
                    ':val': Decimal(str(aum)),
                    ':ts': datetime.utcnow().isoformat()
                }
            )
        except Exception as e:
            logger.error(f"Failed to update AUM for {code}: {e}")
```

### Phase C: Agent Logic Enablement (`mf_agent.py`)
Update the `_filter_funds` method to utilize the newly available `aum` field in the NumPy mask.

```python
# Inside _filter_funds in mf_agent.py
if intent.get('min_aum') is not None:
    # Extract 'aum' field (defaulting to 0.0 for missing data)
    aums = np.array([float(f.get('aum') or 0.0) for f in candidates])
    mask &= (aums >= float(intent['min_aum']))

if intent.get('max_aum') is not None:
    aums = np.array([float(f.get('aum') or 0.0) for f in candidates])
    mask &= (aums <= float(intent['max_aum']))
```

### Phase D: Frontend Unlock (`ComplianceContext.js` & `ComplianceModal.js`)
Once data is flowing, unlock the UI controls:
1. **ComplianceContext.js**: Set `restricted: false` for Rule 8 in `ALL_RULES`.
2. **ComplianceModal.js**: The UI will automatically hide the lock icon and badge once the `restricted` flag is removed.

---

## 3. Step-by-Step Implementation Guide

### Step 1: Manual Data Injection (Testing)
Before building a scraper, verify the logic by manually adding AUM to a few funds:
- Open AWS Console -> DynamoDB -> `mfAmfiNav`.
- Pick 5 Large Cap funds.
- Manually add a Number attribute `aum` (e.g., `5000.50`).
- Run a chat query: *"Show Large Cap funds with AUM > 1000 Cr"* and verify filtering.

### Step 2: Build the AAUM Parser
Create a script in `backend_aws/scripts/aum_sync.py` that downloads the AMFI Excel, parses it using `pandas`, and calls the enrichment method created in Phase B.

### Step 3: Automate the Sync
Add a monthly trigger to your `cron_handler.py` to run the AUM sync on the 10th of every month (after AMFI releases the data).

---

## 4. Expected Results
- **Prompt**: *"Top 5 Mid Cap funds with AUM between 500 and 2000 Cr."*
- **Response**: The agent excludes institutional-sized funds (>2000 Cr) and small micro-funds (<500 Cr), providing a much more targeted list for the user.

> [!TIP]
> **Priority Metric Alignment**: Remember that Rule 10 (Stable Sort) uses AUM as a second-level tiebreaker. Once AUM is present, your ranking results will become significantly more deterministic and institutional-grade.
