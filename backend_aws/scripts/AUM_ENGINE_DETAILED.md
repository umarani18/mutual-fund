# AUM Calculation Engine: Detailed Explanation and AMC Extension Guide

This document explains:
- how the current AUM engine works internally
- how AUM is computed from source data
- how to extend AMC factsheet support (like DSP) for all AMCs

File reference:
- Engine script: `backend_aws/scripts/calculate_aum.py`

---

## 1) What the engine does

The engine computes:
1. **Scheme AUM** (preferred)
2. **Personal AUM** (optional, from transactions)

Core equations:
- `total_units_outstanding = (aum_crore * 10,000,000) / nav`
- `scheme_aum_rupees = nav * total_units_outstanding`
- `scheme_aum_crore = scheme_aum_rupees / 10,000,000`
- `personal_aum_rupees = nav * units_held`

Important:
- NAV alone cannot produce exact scheme AUM.
- Engine first finds a reliable AUM snapshot, then derives units, then computes AUM.

---

## 2) Source priority and fallback logic

The engine uses deterministic priority order:

1. **Backend DB scheme AUM** (`backend_db`)
   - Uses DynamoDB (`mfAmfiNav`) via `AmfiService.get_fund_master()`
   - If `aum` exists, this is treated as scheme-level AUM

2. **AMC factsheet/page parser** (`amc_factsheet_page_dsp`)  
   - Currently implemented for DSP
   - Extracts latest scheme AUM from DSP scheme page

3. **AMFI scheme-wise RSS AAUM** (`amfi_rss_swise`)
   - Uses AMFI `mf_id` + scheme-wise RSS
   - Parses `Average AUM (Rs. in Lacs)` and converts to crore

4. **AMFI monthly category report** (`amfi_monthly_report`)
   - Category-level only fallback
   - Not exact scheme AUM

The response clearly states:
- `aum_crore_source`
- `aum_scope` (`scheme` or `category`)
- `aum_as_on`

---

## 3) NAV acquisition logic

NAV flow:
1. Try backend DB NAV from `get_fund_master`
2. Fallback to MFAPI:
   - `https://api.mfapi.in/mf/<scheme_code>`
   - `https://api.mfapi.in/mf/<scheme_code>/latest` (extra fallback)

Output fields:
- `latest_nav`
- `nav_date`
- `nav_source`

---

## 4) Personal AUM flow

When `--transactions-file` is passed:
- parse CSV or JSON
- sum buy-like units
- subtract redeem-like units

Buy-like:
- `buy`, `purchase`, `sip`, `switch in`, `stp in`, `allotment`

Redeem-like:
- `sell`, `redeem`, `redemption`, `switch out`, `stp out`

Then:
- `units_held` returned
- `personal_aum_rupees` and `personal_aum_crore` returned

---

## 5) Why DSP is newer than many others

DSP has an accessible structured endpoint + scheme page flow:
1. `POST https://www.dspim.com/fc-api?type=landing-page`
2. Resolve scheme URL
3. Parse AUM text from scheme page (example: `7,162.86 crores as of Jan 31, 2026`)

This gives newer monthly-like values than AMFI quarterly RSS in many cases.

---

## 6) How to implement “like DSP” for other AMCs

You should implement an adapter pattern.

## 6.1 Adapter contract

Each adapter function should return:
- `AumSnapshot | None`

Input:
- `scheme_name`
- `fund_house`

Output (if found):
- `aum_crore`
- `as_on_date`
- `source` (example: `amc_factsheet_page_axis`)
- `scope = "scheme"`

## 6.2 Recommended structure

Create an `amc_adapters` module:

- `get_dsp_scheme_aum_snapshot(...)`
- `get_axis_scheme_aum_snapshot(...)`
- `get_hdfc_scheme_aum_snapshot(...)`
- `get_sbi_scheme_aum_snapshot(...)`
- `get_icici_scheme_aum_snapshot(...)`

Dispatcher:
- `get_amc_scheme_aum_snapshot(scheme_name, fund_house)`
  - normalize fund house
  - choose adapter
  - return first valid snapshot

## 6.3 Integration point

In `main()` of `calculate_aum.py`, replace DSP-only check with:
- generic AMC dispatcher first
- then AMFI RSS fallback
- then AMFI category fallback

Priority should remain:
- DB > AMC adapter > AMFI RSS > AMFI category

---

## 7) Implementation checklist for a new AMC

Example: Axis

1. Identify source endpoint/page
- factsheet list API or download page
- scheme detail page where AUM is shown

2. Build deterministic matching
- map requested `scheme_name` to AMC scheme entry
- prefer exact normalized match
- otherwise controlled fuzzy match

3. Parse AUM + date
- parse numeric AUM (crore/lakh conversion handled explicitly)
- parse as-on date

4. Return `AumSnapshot(scope="scheme")`

5. Add adapter to dispatcher

6. Add tests with known scheme(s)
- verify source label
- verify `aum_scope == scheme`
- verify expected value range and date parsed

---

## 8) Data quality and conversion rules

Use strict conversion rules:
- If AUM in Lacs: `crore = lacs / 100`
- If AUM in Rupees: `crore = rupees / 10,000,000`
- If text parse uncertain: return `None` (do not guess)

Never silently mix:
- category AUM into scheme AUM

If only category AUM exists:
- keep `aum_scope = category`
- set `scheme_aum_unavailable_reason`

---

## 9) Performance strategy for all-funds mode

Current all-funds mode can be slow because of many network calls.

Improve with:
1. Cache AMC `mf_id` map (already present)
2. Cache AMFI RSS parsed rows by `mf_id` (already present)
3. Add parallel processing per AMC group
4. Add persistent disk cache for AMC factsheet responses (daily TTL)
5. Use `--max-schemes` for smoke tests

---

## 10) Commands for testing

Single scheme:

```powershell
python backend_aws/scripts/calculate_aum.py --scheme-code 119250
```

Personal AUM:

```powershell
python backend_aws/scripts/calculate_aum.py --scheme-code 120503 --transactions-file path\to\transactions.csv
```

All funds (sample):

```powershell
python backend_aws/scripts/calculate_aum.py --all-funds --max-schemes 25 --output-file backend_aws/data/aum_all_funds_sample.json
```

All funds (full):

```powershell
python backend_aws/scripts/calculate_aum.py --all-funds --output-file backend_aws/data/aum_all_funds.json
```

---

## 11) What to tell stakeholders

Use this summary:
- Engine is deterministic and source-prioritized.
- It computes AUM from NAV + trusted AUM snapshot by deriving units.
- It clearly labels source and scope to prevent misuse.
- DSP has newest monthly-like implementation today.
- Other AMCs can be onboarded with the same adapter pattern.

