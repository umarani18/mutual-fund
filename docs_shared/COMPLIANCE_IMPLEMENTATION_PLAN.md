# Implementation Plan: Mutual Fund Compliance & Standardization Logic

## Flow Diagram: Logic Module Categorization

```text
       +-----------------------------------------------------------+
       |                 AI AGENT ORCHESTRATION                    |
       |            MutualFundAgent (agents/mf_agent.py)           |
       +-----------------------------------------------------------+
                     |                         |
                     v                         v
       +---------------------------+   +---------------------------+
       |   STEP 1: INTENT PARSE    |   |   STEP 2: BASE FILTERING  |
       |   (Groq / LLM Engine)     |   |   (Vectorized NumPy)      |
       +---------------------------+   +---------------------------+
                     |                         |
                     +------------+------------+
                                  |
                                  v
       +-----------------------------------------------------------+
       |           COMPLIANCE & STANDARDIZATION STACK              |
       |             (utils/compliance_logic.py)                   |
       +-----------------------------------------------------------+
             |                    |                    |
             v                    v                    v
+--------------------+   +--------------------+   +--------------------+
|  LOGIC MODULE 1:   |   |  LOGIC MODULE 2:   |   |  LOGIC MODULE 3:   |
|  ACTIVE STATUS     |   |  CATEGORY PURITY   |   |  PLAN NORMALIZATION|
|  (Exclude Merged)  |   |  (SEBI Purity)     |   |  (Direct Growth)   |
+--------------------+   +--------------------+   +--------------------+
             |                    |                    |
             +------------+-------+-------+------------+
                          |
                          v
       +-----------------------------------------------------------+
       |             FINAL RESEARCH OUTPUT & RESPONSE              |
       +-----------------------------------------------------------+
```

## 1. Objective
To enhance the reliability and compliance of the FinChat recommendation engine by implementing three strict logic layers:
*   **MF_ACTIVE_STATUS_VALIDATION**: Ensure visibility only into investable, non-merged schemes.
*   **MF_CATEGORY_PURITY_ENFORCEMENT**: Restrict peer comparisons to official SEBI category mappings.
*   **MF_PLAN_STANDARDIZATION**: Eliminate performance skew by strictly isolating Direct vs. Regular and Growth vs. IDCW plans.

---

## 2. Architectural Overview
The logic will be integrated into the existing **Extract -> Filter -> Rank** pipeline of the `MutualFundAgent`. It will act as a "Post-Filter Compliance Stack" immediately following the vectorized NumPy filtering.

### Data Flow:
1.  **Ingestion**: `AmfiService` parses AMFI files and tags items with `plan_type` (Direct/Regular) and `variant_type` (Growth/IDCW).
2.  **Storage**: These tags are persisted in DynamoDB.
3.  **Extraction**: `MutualFundAgent` identifies the user's intent (e.g., preference for Direct plans).
4.  **Compliance Filter**: The `MFComplianceEnforcement` utility processes the candidate list through the three logic modules.

---

## 3. High-Accuracy Logic Modules

### Module 1: `MF_ACTIVE_STATUS_VALIDATION`
*   **Logic**: Exclude any record where current status is non-active.
*   **Identification**: 
    *   Exclude schemes where `nav` is 0 or missing.
    *   Exclude schemes where `scheme_type` is "Close Ended".
    *   Regex-based exclusion for names containing strings like "Merged", "Wound Up", "Liquidated", or "Suspended".
*   **Performance**: Stream-based filtering during candidates collection.

### Module 2: `MF_CATEGORY_PURITY_ENFORCEMENT`
*   **Logic**: Strict equality check between the scheme's SEBI category and the target search category.
*   **Engine Behavior**: If a user asks for "Large Cap", the system will *not* suggest "Flexi Cap" even if returns are higher, unless explicitly requested.
*   **Validation**: Uses the precomputed `category` field in DynamoDB, which is mapped during AMFI ingestion based on standardized headers.

### Module 3: `MF_PLAN_STANDARDIZATION`
*   **Logic**: Prevent the mixing of dissimilar cost structures.
*   **Engine Behavior**: 
    *   **Default**: Direct Growth (statistically best for wealth generation).
    *   **Isolation**: In a ranked list, a Fund's Regular variant will never be compared against another Fund's Direct variant.
*   **Matching**: Uses `plan_type` and `variant_type` extracted using name-parsing logic (`Direct` keyword detection).

---

## 4. Code Structure & Reusability

| File Path | Responsibility |
| :--- | :--- |
| `utils/compliance_logic.py` | Dedicated utility class `MFComplianceEnforcement` containing the logic gates. |
| `services/amfi_service.py` | Responsible for classification during data sync. |
| `agents/mf_agent.py` | Orchestrates the compliance stack within the `_filter_funds` method. |

---

## 5. High-Performance Strategy
To maintain the required low-latency (< 3s) response:
1.  **Vectorized Mapping**: Grouping and status identification happen at ingestion, reducing runtime complexity to a simple O(1) attribute check.
2.  **Stateless Utility**: `MFComplianceEnforcement` is designed as a stateless static-method class for maximum thread-safety during parallel processing.
3.  **Strict Early Exit**: Funds failing the active status check are discarded before any LLM analysis is triggered, saving significant compute costs.

---

## 6. Implementation Timeline
1.  **Phase 1**: Developed `compliance_logic.py` core utility.
2.  **Phase 2**: Overhauling `amfi_service.py` to support deep metadata classification.
3.  **Phase 3**: Updating `MutualFundAgent` to enforce these rules during the conversation flow.
4.  **Phase 4**: Verification through `test_query.py` with specific compliance-heavy prompts.
