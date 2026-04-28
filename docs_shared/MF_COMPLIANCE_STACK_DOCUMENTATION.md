# Mutual Fund Compliance Stack Documentation

This document provides a comprehensive breakdown of all 17 Mutual Fund Logic Rules. It distinguishes between **Default Rules** (which the system applies automatically to ensure basic data integrity) and **Selectable Modules** (which can be toggled via the compliance stack).

## 📊 Full Rule Registry (1-17)

| ID | Module Name | Primary Function | Type | Status |
| :--- | :--- | :--- | :--- | :--- |
| **1** | `MF_ACTIVE_STATUS_VALIDATION` | Excludes merged, wound-up, and zero-NAV funds. | **Filter** | **Default** |
| **2** | `MF_CATEGORY_PURITY_ENFORCEMENT` | Strict SEBI category matching (prevent category mixing). | **Filter** | **Selectable** |
| **3** | `MF_PLAN_STANDARDIZATION` | Isolates Direct/Regular and Growth/IDCW variants. | **Filter** | **Selectable** |
| **4** | `MF_NAME_CLEANSING_PARSER` | Normalizes fund names and removes common typos from queries. | **Parser** | **Default** |
| **5** | `MF_PERIOD_ALIGNMENT_ENGINE` | Warns the user when mixed return periods are detected. | **Validation** | **Default** |
| **6** | `MF_NAV_STALENESS_CHECK` | Flags funds with outdated NAV data (> 5 days). | **Enrichment** | **Default** |
| **7** | `MF_AGE_VALIDATION` | Excludes funds lacking history for the requested period. | **Filter** | **Default** |
| **8** | `MF_MIN_AUM_THRESHOLD_FILTER` | Enforces minimum AUM (Assets Under Management) limits. | **Filter** | **Default** |
| **9** | `MF_CATEGORY_BASELINE_CALC` | Attaches category-level averages (vs_category_avg). | **Enrichment** | **Selectable** |
| **10** | `MF_STABLE_SORTING_ENGINE` | Applies the multi-level deterministic primary sort. | **Ranking** | **Default** |
| **11** | `MF_BENCHMARK_INTEGRITY_RULE` | Automatically attaches the official SEBI benchmark code. | **Enrichment** | **Selectable** |
| **12** | `MF_TRAILING_RETURNS_CONSISTENCY`| Validates consistency of 1Y/3Y/5Y return sequences. | **Validation** | **Default** |
| **13** | `MF_RISK_BAND_CLASSIFICATION` | Classifies funds into 5 volatility bands (Very Low-High). | **Enrichment** | **Selectable** |
| **14** | `MF_PORTFOLIO_CONCENTRATION` | Flags high concentration in single stocks/sectors. | **Enrichment** | **Default** |
| **15** | `MF_SUBSET_RANKING_NORMAL` | Normalizes suitability scores to [0-100] scale. | **Ranking** | **Default** |
| **16** | `MF_ADVISORY_TAG_SANITIZATION`| Replaces advisory words with neutral analytical text. | **Compliance**| **Default** |
| **17** | `MF_FILTER_CONFLICT_DETECTOR` | Pre-filter check for contradictory user intents. | **Validation** | **Default** |

---

## 🛠️ Implementation Categories

### 1. Default Rules (Non-Selectable)
These rules are **Hardcoded into the System Architecture**. They run automatically for every request and cannot be disabled because they protect the fundamental accuracy of the response.

*   **Integrity Rules (1, 4, 7, 8)**: Ensure only investable, active funds matching your query are shown.
*   **Safety & Compliance (5, 12, 16, 17)**: Prevents the agent from giving advisory-style recommendations or calculating misleading data.
*   **Data Health (6, 14)**: Flags potential risks like stale data or overly concentrated portfolios.
*   **Ranking Logic (10, 15)**: Ensures the list you see is sorted fairly and standardized.

### 2. Selectable Modules (Compliance Stack)
These are **Modular Rules** implemented in the `apply_compliance_stack` method. They only execute if they are specifically requested (either by the UI or the LLM based on your intent).

*   **Category Purity (2)**: Choose this to strictly stick to one SEBI category.
*   **Plan Standardization (3)**: Choose this to compare only *Direct Growth* or *Regular Growth* plans.
*   **Metric Context (9, 11, 13)**: Choose these to see how a fund ranks against its category average, what its official benchmark is, or how volatile it is relative to the market.

---

## ⚖️ How to use Selectable Modules
To trigger specific selectable modules, include their IDs in your request or intent:

```python
# To enable Category Purity (2) and SEBI Benchmark (11)
intent['compliance_modules'] = [1, 2, 11]
```
The system will then add these high-precision checks to the standard default processing.
