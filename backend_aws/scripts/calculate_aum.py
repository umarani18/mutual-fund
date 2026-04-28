"""
Calculate mutual fund AUM using NAV from backend DB/MFAPI.

Key formulas:
1) Scheme AUM (total): AUM = NAV * total_units_outstanding
2) Units derivation:   total_units_outstanding = (aum_crore * 10_000_000) / nav

This script is deterministic:
- No manual/static numeric overrides are accepted.
- Inputs come only from backend DB / MFAPI / AMFI monthly report / transactions file.
"""

from __future__ import annotations

import argparse
import calendar
import datetime as dt
import html
import io
import json
import os
import re
import sys
from decimal import Decimal
from dataclasses import dataclass
from typing import Optional, Tuple

import boto3
import pandas as pd
import requests
from botocore.exceptions import NoCredentialsError

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_ROOT = os.path.dirname(SCRIPT_DIR)
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

from services.amfi_service import AmfiService  # noqa: E402

_AMFI_MF_ID_MAP_CACHE: Optional[dict] = None
_AMFI_RSS_PARSED_CACHE: dict = {}


@dataclass
class NavSnapshot:
    scheme_code: str
    scheme_name: Optional[str]
    nav: float
    nav_date: Optional[str]
    source: str


@dataclass
class AumSnapshot:
    aum_crore: float
    source: str
    scope: str
    as_on_date: Optional[str]
    matched_category: Optional[str]
    matched_title: Optional[str] = None
    variant_aum_crore: Optional[float] = None
    family_titles: Optional[list] = None


def _safe_float(value) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_slug(text: str) -> str:
    return " ".join((text or "").lower().replace("&", " and ").split())


def _normalize_name(text: str) -> str:
    return " ".join((text or "").lower().split())


def fetch_mfapi_meta(scheme_code: str) -> dict:
    try:
        resp = requests.get(f"https://api.mfapi.in/mf/{scheme_code}", timeout=20)
        resp.raise_for_status()
        payload = resp.json()
        meta = payload.get("meta", {})
        return meta if isinstance(meta, dict) else {}
    except requests.RequestException:
        return {}


def get_latest_nav(
    amfi_service: AmfiService,
    scheme_code: str,
    db_fund: Optional[dict],
) -> Optional[NavSnapshot]:
    """
    1) Try backend DB snapshot first.
    2) Fallback to MFAPI metadata endpoint.
    """
    if db_fund:
        nav = _safe_float(db_fund.get("nav"))
        if nav is not None and nav > 0:
            return NavSnapshot(
                scheme_code=str(scheme_code),
                scheme_name=db_fund.get("scheme_name"),
                nav=nav,
                nav_date=db_fund.get("nav_date"),
                source="backend_db",
            )

    mfapi_meta = fetch_mfapi_meta(scheme_code)
    mfapi_fund = amfi_service.get_fund_master_fallback(scheme_code)
    if mfapi_fund or mfapi_meta:
        nav = _safe_float((mfapi_fund or {}).get("nav"))
        if nav is None:
            try:
                data = requests.get(f"https://api.mfapi.in/mf/{scheme_code}/latest", timeout=20).json().get("data", [])
            except Exception:
                data = []
            nav = _safe_float(data[0].get("nav")) if data else None
            nav_date = amfi_service._parse_mfapi_date(data[0].get("date")) if data else None
        else:
            nav_date = (mfapi_fund or {}).get("nav_date")
        if nav is not None and nav > 0:
            return NavSnapshot(
                scheme_code=str(scheme_code),
                scheme_name=(mfapi_fund or {}).get("scheme_name") or mfapi_meta.get("scheme_name"),
                nav=nav,
                nav_date=nav_date,
                source="mfapi",
            )

    return None


def get_db_fund_once(amfi_service: AmfiService, scheme_code: str) -> Tuple[Optional[dict], Optional[str]]:
    """
    Fetch DynamoDB fund master once to avoid duplicate credential errors/log noise.
    """
    try:
        # Avoid noisy "Unable to locate credentials" logs when local AWS auth is not set.
        if boto3.Session().get_credentials() is None:
            return None, "aws_credentials_missing_db_lookup_skipped"
        return amfi_service.get_fund_master(scheme_code), None
    except Exception as exc:
        return None, str(exc)


def get_category_from_data(
    amfi_service: AmfiService,
    db_fund: dict,
    scheme_name: Optional[str],
    mfapi_scheme_category: Optional[str],
) -> str:
    if mfapi_scheme_category:
        # Example: "Equity Scheme - Large Cap Fund" -> "Large Cap Fund"
        if "-" in mfapi_scheme_category:
            return mfapi_scheme_category.split("-", 1)[1].strip()
        return mfapi_scheme_category.strip()
    category = (db_fund.get("category") or "").strip() if db_fund else ""
    if category:
        return category
    if scheme_name:
        return amfi_service.extract_category(scheme_name)
    return "Unknown"


def _latest_amfi_monthly_report_url(lookback_months: int = 15) -> Optional[Tuple[str, str]]:
    """
    Returns the latest available AMFI monthly report URL and period string.
    Format: https://portal.amfiindia.com/spages/amjan2026repo.xls
    """
    now = dt.date.today()
    month_codes = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    session = requests.Session()
    for i in range(lookback_months):
        year = now.year
        month = now.month - i
        while month <= 0:
            month += 12
            year -= 1
        mcode = month_codes[month - 1]
        url = f"https://portal.amfiindia.com/spages/am{mcode}{year}repo.xls"
        try:
            head = session.head(url, timeout=10, allow_redirects=True)
            if head.status_code == 200:
                return url, f"{calendar.month_name[month]} {year}"
        except requests.RequestException:
            continue
    return None


def _get_amfi_mf_id_map() -> dict:
    """
    Parse AMFI download-factsheets page and extract mf_name -> mf_id map.
    """
    global _AMFI_MF_ID_MAP_CACHE
    if _AMFI_MF_ID_MAP_CACHE is not None:
        return _AMFI_MF_ID_MAP_CACHE
    try:
        page = requests.get("https://www.amfiindia.com/online-center/download-factsheets", timeout=30).text
    except requests.RequestException:
        _AMFI_MF_ID_MAP_CACHE = {}
        return _AMFI_MF_ID_MAP_CACHE

    pattern = r'\\\"mf_id\\\":\\\"(\d+)\\\",\\\"mf_name\\\":\\\"([^\\\"]+)\\\"'
    pairs = re.findall(pattern, page)
    mapping = {}
    for mf_id, mf_name in pairs:
        mapping[_normalize_name(mf_name)] = mf_id
    _AMFI_MF_ID_MAP_CACHE = mapping
    return _AMFI_MF_ID_MAP_CACHE


def _resolve_mf_id_for_fund_house(fund_house: str, mf_map: dict) -> Optional[str]:
    target = _normalize_name(fund_house)
    if not target:
        return None
    if target in mf_map:
        return mf_map[target]
    for k, v in mf_map.items():
        if target in k or k in target:
            return v
    return None


def _get_amfi_rss_scheme_rows(mf_id: str) -> list:
    if mf_id in _AMFI_RSS_PARSED_CACHE:
        return _AMFI_RSS_PARSED_CACHE[mf_id]
    url = f"https://portal.amfiindia.com/RssNAV.aspx?swise=y&mf={mf_id}"
    try:
        xml = requests.get(url, timeout=30).text
    except requests.RequestException:
        _AMFI_RSS_PARSED_CACHE[mf_id] = []
        return _AMFI_RSS_PARSED_CACHE[mf_id]
    if "<item>" not in xml:
        _AMFI_RSS_PARSED_CACHE[mf_id] = []
        return _AMFI_RSS_PARSED_CACHE[mf_id]

    items = re.findall(r"<item>(.*?)</item>", xml, flags=re.S | re.I)
    parsed = []
    for item in items:
        t_match = re.search(r"<title>(.*?)</title>", item, flags=re.S | re.I)
        if not t_match:
            continue
        title = html.unescape(t_match.group(1)).strip()
        v_match = re.search(
            r"Average AUM\(Rs\. in Lacs\)\s*</b></td>\s*<td[^>]*>\s*([0-9,]+(?:\.[0-9]+)?)",
            item,
            flags=re.I,
        )
        if not v_match:
            continue
        p_match = re.search(
            r"AAUM for the quarter\s*</b></td>\s*<td[^>]*>\s*([^<]+)",
            item,
            flags=re.I,
        )
        lacs = float(v_match.group(1).replace(",", ""))
        parsed.append(
            {
                "title": title,
                "title_norm": _normalize_name(title),
                "lacs": lacs,
                "period": p_match.group(1).strip() if p_match else None,
            }
        )
    _AMFI_RSS_PARSED_CACHE[mf_id] = parsed
    return _AMFI_RSS_PARSED_CACHE[mf_id]


def get_dsp_scheme_aum_snapshot(scheme_name: str) -> Optional[AumSnapshot]:
    """
    DSP AMC scheme page parser (monthly-ish, often newer than AMFI quarterly AAUM RSS).
    """
    try:
        landing = requests.post("https://www.dspim.com/fc-api?type=landing-page", timeout=30).json()
    except Exception:
        return None

    scheme_base = _normalize_name((scheme_name or "").split(" - ")[0])
    if not scheme_base:
        return None

    candidates = []
    for _, bucket in landing.items():
        if not isinstance(bucket, dict):
            continue
        for _, entry in bucket.items():
            if not isinstance(entry, dict):
                continue
            nm = entry.get("scheme_name", "")
            nm_norm = _normalize_name(nm)
            if scheme_base and (scheme_base in nm_norm or nm_norm in scheme_base):
                candidates.append(entry)

    if not candidates:
        return None

    # Prefer entry whose name most closely matches the requested scheme base.
    candidates.sort(key=lambda e: abs(len(_normalize_name(e.get("scheme_name", ""))) - len(scheme_base)))
    chosen = candidates[0]
    scheme_url = chosen.get("scheme_url", "")
    if not scheme_url:
        return None

    full_url = f"https://www.dspim.com{scheme_url}"
    try:
        html_doc = requests.get(full_url, timeout=30, headers={"User-Agent": "Mozilla/5.0"}).text
    except requests.RequestException:
        return None

    aum_match = re.search(r"font-weight-semibold\">\s*([0-9,]+(?:\.[0-9]+)?)\s*crores", html_doc, flags=re.I)
    if not aum_match:
        return None
    as_on_match = re.search(r"as of\s+([A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})", html_doc, flags=re.I)

    aum_crore = float(aum_match.group(1).replace(",", ""))
    as_on = as_on_match.group(1).strip() if as_on_match else None
    return AumSnapshot(
        aum_crore=aum_crore,
        source="amc_factsheet_page_dsp",
        scope="scheme",
        as_on_date=as_on,
        matched_category=None,
        matched_title=chosen.get("scheme_name"),
    )


def get_amc_scheme_aum_snapshot(scheme_name: str, fund_house: str) -> Optional[AumSnapshot]:
    """
    AMC factsheet/page dispatcher.
    Currently DSP is implemented; other AMCs can be added here with the same contract.
    """
    fund_house_norm = _normalize_name(fund_house or "")
    scheme_name_norm = _normalize_name(scheme_name or "")
    if "dsp" in fund_house_norm or scheme_name_norm.startswith("dsp "):
        return get_dsp_scheme_aum_snapshot(scheme_name)
    return None


def get_amfi_scheme_aum_snapshot(scheme_name: str, fund_house: str) -> Optional[AumSnapshot]:
    """
    Official AMFI scheme-wise AAUM via RSS:
    https://portal.amfiindia.com/RssNAV.aspx?swise=y&mf=<mf_id>
    AAUM is reported in lacs; converted to crore.
    """
    mf_map = _get_amfi_mf_id_map()
    mf_id = _resolve_mf_id_for_fund_house(fund_house, mf_map)
    if not mf_id:
        return None

    parsed = _get_amfi_rss_scheme_rows(mf_id)
    if not parsed:
        return None

    target_norm = _normalize_name(scheme_name)
    exact = next((r for r in parsed if r["title_norm"] == target_norm), None)

    scheme_base = scheme_name.split(" - ")[0].strip()
    scheme_base_norm = _normalize_name(scheme_base)
    family = [r for r in parsed if r["title_norm"].startswith(f"{scheme_base_norm} -")]

    if family:
        family_lacs = sum(r["lacs"] for r in family)
        return AumSnapshot(
            aum_crore=family_lacs / 100.0,
            source="amfi_rss_swise",
            scope="scheme",
            as_on_date=family[0]["period"],
            matched_category=None,
            matched_title=scheme_base,
            variant_aum_crore=(exact["lacs"] / 100.0) if exact else None,
            family_titles=[r["title"] for r in family],
        )

    if exact:
        return AumSnapshot(
            aum_crore=exact["lacs"] / 100.0,
            source="amfi_rss_swise",
            scope="scheme",
            as_on_date=exact["period"],
            matched_category=None,
            matched_title=exact["title"],
            variant_aum_crore=exact["lacs"] / 100.0,
            family_titles=[exact["title"]],
        )
    return None


def get_all_dynamodb_funds(amfi_service: AmfiService) -> Tuple[list, Optional[str]]:
    """
    Scan all scheme rows from DynamoDB.
    """
    try:
        if boto3.Session().get_credentials() is None:
            return [], "aws_credentials_missing_db_scan_skipped"
        items = []
        scan_kwargs = {}
        while True:
            resp = amfi_service.table.scan(**scan_kwargs)
            items.extend(resp.get("Items", []))
            if not resp.get("LastEvaluatedKey"):
                break
            scan_kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        return items, None
    except Exception as exc:
        return [], f"db_scan_failed: {exc}"


def _parse_amfi_monthly_category_report(url: str) -> Optional[pd.DataFrame]:
    """
    Parses AMFI monthly repo and extracts category-level Net AUM / Avg AUM in crore.
    """
    try:
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
    except requests.RequestException:
        return None

    content = io.BytesIO(resp.content)
    try:
        raw = pd.read_excel(content)
    except Exception:
        return None

    header_row_idx = None
    for idx, row in raw.iterrows():
        row_values = [str(v) for v in row.values]
        if any("Scheme Name" in v for v in row_values) and any("Net Assets Under Management" in v for v in row_values):
            header_row_idx = idx
            break
    if header_row_idx is None:
        return None

    raw.columns = raw.iloc[header_row_idx]
    df = raw.iloc[header_row_idx + 1 :].copy()

    cat_col = next((c for c in df.columns if "Scheme Name" in str(c)), None)
    net_col = next((c for c in df.columns if "Net Assets Under Management as on" in str(c)), None)
    avg_col = next((c for c in df.columns if "Average Net Assets Under Management" in str(c)), None)
    if not cat_col or not net_col:
        return None

    cols = [cat_col, net_col] + ([avg_col] if avg_col else [])
    out = df[cols].copy()
    out.columns = ["category", "net_aum_crore"] + (["avg_aum_crore"] if avg_col else [])
    out = out[out["category"].notna()].copy()
    out["category"] = out["category"].astype(str).str.strip()
    out["net_aum_crore"] = pd.to_numeric(out["net_aum_crore"], errors="coerce")
    if "avg_aum_crore" in out.columns:
        out["avg_aum_crore"] = pd.to_numeric(out["avg_aum_crore"], errors="coerce")
    out["category_slug"] = out["category"].map(_to_slug)
    out = out[out["net_aum_crore"].notna()]
    return out


def get_amfi_monthly_aum_snapshot(category: str) -> Optional[AumSnapshot]:
    """
    Category-level fallback from AMFI monthly report.
    """
    report_meta = _latest_amfi_monthly_report_url()
    if not report_meta:
        return None
    report_url, report_period = report_meta
    report_df = _parse_amfi_monthly_category_report(report_url)
    if report_df is None or report_df.empty:
        return None

    category_slug = _to_slug(category)
    report_df = report_df[report_df["net_aum_crore"].notna()].copy()

    coarse_map = {
        "debt": "sub total - i",
        "equity": "sub total - ii",
        "hybrid": "sub total - iii",
        "index": "index funds",
        "elss": "elss",
        "liquid": "liquid fund",
        "gilt": "gilt fund",
    }

    match = pd.DataFrame()
    if category_slug in coarse_map:
        key = coarse_map[category_slug]
        if key.startswith("sub total - "):
            match = report_df[
                report_df["category_slug"].eq(key) | report_df["category_slug"].str.startswith(f"{key} ", na=False)
            ]
        else:
            match = report_df[report_df["category_slug"].str.contains(key, na=False)]
        if category_slug in {"elss", "index", "liquid", "gilt"}:
            exact = report_df[report_df["category_slug"] == key]
            if not exact.empty:
                match = exact

    if match.empty:
        exact = report_df[report_df["category_slug"] == category_slug]
        if not exact.empty:
            match = exact

    if match.empty and category_slug:
        match = report_df[report_df["category_slug"].str.contains(category_slug, na=False)]

    if match.empty:
        return None

    row = match.sort_values("net_aum_crore", ascending=False).iloc[0]
    aum_crore = float(row["net_aum_crore"])
    return AumSnapshot(
        aum_crore=aum_crore,
        source="amfi_monthly_report",
        scope="category",
        as_on_date=report_period,
        matched_category=str(row["category"]),
    )


def _calculate_units_from_transactions(path: str) -> Tuple[Optional[float], Optional[str]]:
    """
    Deterministic units from transaction history file (CSV/JSON).
    CSV columns supported (case-insensitive):
    - type/txn_type/transaction_type
    - units/qty/quantity
    Buy-like types add units, redeem-like types subtract units.
    """
    if not os.path.exists(path):
        return None, f"transactions_file_not_found: {path}"

    ext = os.path.splitext(path)[1].lower()
    rows = []
    try:
        if ext == ".csv":
            df = pd.read_csv(path)
            rows = df.to_dict("records")
        elif ext == ".json":
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("transactions"), list):
                rows = data["transactions"]
            elif isinstance(data, list):
                rows = data
            else:
                return None, "transactions_file_invalid_json_structure"
        else:
            return None, "transactions_file_unsupported_format_use_csv_or_json"
    except Exception as exc:
        return None, f"transactions_parse_error: {exc}"

    buy_words = {"buy", "purchase", "sip", "switch in", "stp in", "allotment"}
    sell_words = {"sell", "redeem", "redemption", "switch out", "stp out"}
    units_held = 0.0

    for row in rows:
        norm = {str(k).strip().lower(): v for k, v in row.items()}
        t = str(norm.get("type") or norm.get("txn_type") or norm.get("transaction_type") or "").strip().lower()
        units = _safe_float(norm.get("units") or norm.get("qty") or norm.get("quantity"))
        if units is None:
            continue
        if any(w in t for w in buy_words):
            units_held += units
        elif any(w in t for w in sell_words):
            units_held -= units

    return units_held, None


def build_response(
    nav_snapshot: NavSnapshot,
    category: str,
    db_aum_crore: Optional[float],
    amfi_monthly_aum: Optional[AumSnapshot],
    investor_units: Optional[float],
    investor_units_error: Optional[str],
    nav_history_points: Optional[int],
) -> dict:
    response = {
        "scheme_code": nav_snapshot.scheme_code,
        "scheme_name": nav_snapshot.scheme_name,
        "category": category,
        "latest_nav": nav_snapshot.nav,
        "nav_date": nav_snapshot.nav_date,
        "nav_source": nav_snapshot.source,
        "formula_scheme_aum": "scheme_aum = latest_nav * total_units_outstanding",
        "formula_units_from_aum": "total_units_outstanding = (aum_crore * 10_000_000) / latest_nav",
        "formula_personal_aum": "personal_aum = latest_nav * units_held",
    }

    aum_snapshot: Optional[AumSnapshot] = None
    if db_aum_crore is not None and db_aum_crore > 0:
        aum_snapshot = AumSnapshot(
            aum_crore=db_aum_crore,
            source="backend_db",
            scope="scheme",
            as_on_date=nav_snapshot.nav_date,
            matched_category=None,
        )
    elif amfi_monthly_aum is not None:
        aum_snapshot = amfi_monthly_aum

    if aum_snapshot is not None:
        derived_units = (aum_snapshot.aum_crore * 10_000_000) / nav_snapshot.nav
        scheme_aum_rupees = nav_snapshot.nav * derived_units
        response["aum_crore_source"] = aum_snapshot.source
        response["aum_scope"] = aum_snapshot.scope
        response["aum_as_on"] = aum_snapshot.as_on_date
        response["aum_crore"] = aum_snapshot.aum_crore
        if aum_snapshot.matched_category:
            response["aum_matched_category"] = aum_snapshot.matched_category
        if aum_snapshot.matched_title:
            response["aum_matched_title"] = aum_snapshot.matched_title
        if aum_snapshot.variant_aum_crore is not None:
            response["variant_aum_crore"] = aum_snapshot.variant_aum_crore
        if aum_snapshot.family_titles:
            response["family_variants_count"] = len(aum_snapshot.family_titles)
        if aum_snapshot.scope == "scheme":
            response["total_units_outstanding_derived"] = derived_units
            response["scheme_aum_rupees"] = scheme_aum_rupees
            response["scheme_aum_crore"] = scheme_aum_rupees / 10_000_000
        else:
            response["category_units_reference_derived"] = derived_units
            response["category_aum_rupees_reference"] = scheme_aum_rupees
            response["category_aum_crore_reference"] = scheme_aum_rupees / 10_000_000
            response["scheme_aum_unavailable_reason"] = (
                "Only category-level AUM is available from AMFI monthly repo; scheme-level AUM is not present."
            )
    else:
        response["scheme_aum_unavailable_reason"] = (
            "Scheme AUM snapshot not found in DB and AMFI monthly category mapping failed."
        )
        response["required_for_exact_scheme_aum"] = [
            "total_units_outstanding for same NAV date, OR",
            "official scheme_aum value from source (to derive units deterministically).",
        ]

    if investor_units_error:
        response["personal_units_warning"] = investor_units_error
    elif investor_units is not None:
        response["units_held"] = investor_units
        response["personal_aum_rupees"] = nav_snapshot.nav * investor_units
        response["personal_aum_crore"] = (nav_snapshot.nav * investor_units) / 10_000_000

    if nav_history_points is not None:
        response["nav_history_points"] = nav_history_points

    response["what_else_required"] = [
        "Exact scheme AUM requires total units outstanding for the same NAV date.",
        "AMFI monthly repo gives category-level AUM; it is a fallback and not scheme-level AUM.",
        "If source gives scheme AUM (crore), units can be derived deterministically from NAV.",
        "NAV history helps return analysis; it does not provide units outstanding by itself.",
    ]
    return response


def _persist_aum_to_dynamodb(amfi_service: AmfiService, scheme_code: str, response: dict) -> Tuple[bool, Optional[str]]:
    """
    Persist resolved AUM fields for a scheme into DynamoDB.
    """
    aum_crore = _safe_float(response.get("aum_crore"))
    if aum_crore is None or aum_crore <= 0:
        return False, "aum_unavailable"

    update_set = [
        "aum = :aum",
        "aum_source = :source",
        "aum_scope = :scope",
        "aum_updated_at = :updated_at",
    ]
    attr_vals = {
        ":aum": Decimal(str(aum_crore)),
        ":source": str(response.get("aum_crore_source") or "unknown"),
        ":scope": str(response.get("aum_scope") or "unknown"),
        ":updated_at": dt.datetime.now(dt.UTC).isoformat(),
    }

    if response.get("aum_as_on"):
        update_set.append("aum_as_on = :as_on")
        attr_vals[":as_on"] = str(response["aum_as_on"])
    if response.get("aum_matched_category"):
        update_set.append("aum_matched_category = :matched_category")
        attr_vals[":matched_category"] = str(response["aum_matched_category"])
    if response.get("aum_matched_title"):
        update_set.append("aum_matched_title = :matched_title")
        attr_vals[":matched_title"] = str(response["aum_matched_title"])

    try:
        amfi_service.table.update_item(
            Key={"scheme_code": str(scheme_code)},
            UpdateExpression=f"SET {', '.join(update_set)}",
            ExpressionAttributeValues=attr_vals,
        )
        return True, None
    except NoCredentialsError:
        return False, "aws_credentials_missing_db_update_skipped"
    except Exception as exc:
        return False, f"db_update_failed: {exc}"


def _import_aum_file_to_dynamodb(
    amfi_service: AmfiService,
    import_file: str,
    default_source: str,
) -> dict:
    """
    Bulk import scheme-level AUM rows into DynamoDB.
    Accepted formats:
    - CSV with columns: scheme_code,aum_crore[,aum_as_on,aum_source,aum_scope,aum_matched_title,aum_matched_category]
    - JSON list/dict with same keys
    """
    if not os.path.exists(import_file):
        return {"status": "error", "error": f"import_file_not_found: {import_file}"}

    ext = os.path.splitext(import_file)[1].lower()
    rows = []
    try:
        if ext == ".csv":
            rows = pd.read_csv(import_file).to_dict("records")
        elif ext == ".json":
            with open(import_file, "r", encoding="utf-8") as f:
                payload = json.load(f)
            if isinstance(payload, dict) and isinstance(payload.get("data"), list):
                rows = payload["data"]
            elif isinstance(payload, list):
                rows = payload
            else:
                return {"status": "error", "error": "import_file_invalid_json_structure"}
        else:
            return {"status": "error", "error": "import_file_unsupported_format_use_csv_or_json"}
    except Exception as exc:
        return {"status": "error", "error": f"import_parse_failed: {exc}"}

    if boto3.Session().get_credentials() is None:
        return {"status": "error", "error": "aws_credentials_missing_db_import_skipped"}

    updated = 0
    skipped = 0
    errors = []
    for row in rows:
        scheme_code = str(row.get("scheme_code") or "").strip()
        aum_crore = _safe_float(row.get("aum_crore"))
        if not scheme_code or aum_crore is None or aum_crore <= 0:
            skipped += 1
            continue

        aum_source = str(row.get("aum_source") or default_source)
        aum_scope = str(row.get("aum_scope") or "scheme")
        aum_as_on = row.get("aum_as_on")
        aum_matched_title = row.get("aum_matched_title")
        aum_matched_category = row.get("aum_matched_category")

        update_set = [
            "aum = :aum",
            "aum_source = :source",
            "aum_scope = :scope",
            "aum_updated_at = :updated_at",
        ]
        attr_vals = {
            ":aum": Decimal(str(aum_crore)),
            ":source": aum_source,
            ":scope": aum_scope,
            ":updated_at": dt.datetime.now(dt.UTC).isoformat(),
        }
        if aum_as_on:
            update_set.append("aum_as_on = :as_on")
            attr_vals[":as_on"] = str(aum_as_on)
        if aum_matched_title:
            update_set.append("aum_matched_title = :matched_title")
            attr_vals[":matched_title"] = str(aum_matched_title)
        if aum_matched_category:
            update_set.append("aum_matched_category = :matched_category")
            attr_vals[":matched_category"] = str(aum_matched_category)

        try:
            amfi_service.table.update_item(
                Key={"scheme_code": scheme_code},
                UpdateExpression=f"SET {', '.join(update_set)}",
                ExpressionAttributeValues=attr_vals,
            )
            updated += 1
        except Exception as exc:
            errors.append({"scheme_code": scheme_code, "error": str(exc)})

    out = {
        "status": "ok",
        "import_file": import_file,
        "total_rows": len(rows),
        "updated_rows": updated,
        "skipped_rows": skipped,
        "error_count": len(errors),
    }
    if errors:
        out["errors_sample"] = errors[:20]
    return out


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Calculate scheme/personal AUM using deterministic DB/MFAPI/AMFI monthly data."
    )
    parser.add_argument("--scheme-code", required=False, help="AMFI scheme code (e.g., 120503)")
    parser.add_argument(
        "--all-funds",
        action="store_true",
        help="Compute AUM for all schemes available in AMFI NAVAll snapshot.",
    )
    parser.add_argument(
        "--output-file",
        default=None,
        help="Output JSON file path (recommended with --all-funds).",
    )
    parser.add_argument(
        "--max-schemes",
        type=int,
        default=None,
        help="Optional cap on number of schemes processed (useful for quick testing).",
    )
    parser.add_argument(
        "--transactions-file",
        default=None,
        help="Optional CSV/JSON transaction file to compute personal units and personal AUM.",
    )
    parser.add_argument(
        "--include-nav-history-count",
        action="store_true",
        help="Fetch NAV history and include number of data points in output.",
    )
    parser.add_argument(
        "--update-dynamodb",
        action="store_true",
        help="With --all-funds, persist resolved AUM fields back to DynamoDB for each scheme.",
    )
    parser.add_argument(
        "--import-aum-file",
        default=None,
        help="Optional CSV/JSON file to bulk import AUM into DynamoDB (requires scheme_code,aum_crore).",
    )
    parser.add_argument(
        "--import-aum-source",
        default="amc_factsheet_bulk_import",
        help="Default source label used with --import-aum-file when a row does not provide aum_source.",
    )
    args = parser.parse_args()
    if not args.all_funds and not args.scheme_code and not args.import_aum_file:
        parser.error("--scheme-code is required unless --all-funds is used.")
    if args.update_dynamodb and not args.all_funds:
        parser.error("--update-dynamodb can be used only with --all-funds.")

    amfi_service = AmfiService()
    if args.import_aum_file:
        result = _import_aum_file_to_dynamodb(
            amfi_service=amfi_service,
            import_file=args.import_aum_file,
            default_source=args.import_aum_source,
        )
        print(json.dumps(result, indent=2))
        return 0 if result.get("status") == "ok" else 1

    if args.all_funds:
        enable_db_updates = bool(args.update_dynamodb)
        db_update_warning = None
        if enable_db_updates and boto3.Session().get_credentials() is None:
            enable_db_updates = False
            db_update_warning = "aws_credentials_missing_db_update_disabled"

        rows, db_scan_warning = get_all_dynamodb_funds(amfi_service)
        row_source = "dynamodb"
        if not rows:
            row_source = "amfi_navall_fallback"
            rows = amfi_service._fetch_from_amfi()
            if not rows:
                print(
                    json.dumps(
                        {"error": "Failed to load funds from DynamoDB and AMFI NAVAll fallback."},
                        indent=2,
                    )
                )
                return 1
            unique = {}
            for row in rows:
                code = str(row.get("scheme_code", "")).strip()
                if code and code not in unique:
                    unique[code] = row
            rows = list(unique.values())

        results = []
        for row in rows:
            if args.max_schemes is not None and len(results) >= args.max_schemes:
                break
            nav_val = _safe_float(row.get("nav"))
            if nav_val is None or nav_val <= 0:
                continue
            nav_snapshot = NavSnapshot(
                scheme_code=str(row.get("scheme_code")),
                scheme_name=row.get("scheme_name"),
                nav=nav_val,
                nav_date=row.get("nav_date"),
                source="backend_db" if row_source == "dynamodb" else "amfi_navall",
            )
            db_error = None
            if row_source == "dynamodb":
                db_fund = row or {}
            else:
                db_fund = {}
                db_fund, db_error = get_db_fund_once(amfi_service, nav_snapshot.scheme_code)
                db_fund = db_fund or {}
            db_aum_crore = _safe_float(db_fund.get("aum"))

            category = row.get("category") or db_fund.get("category") or "Unknown"
            fund_house = row.get("amc_name") or db_fund.get("amc_name") or ""
            amc_scheme_aum = get_amc_scheme_aum_snapshot(nav_snapshot.scheme_name or "", fund_house) if db_aum_crore is None else None
            amfi_scheme_aum = get_amfi_scheme_aum_snapshot(nav_snapshot.scheme_name or "", fund_house)
            amfi_monthly_aum = None
            if amc_scheme_aum is None and amfi_scheme_aum is None:
                amfi_monthly_aum = get_amfi_monthly_aum_snapshot(category)
            response = build_response(
                nav_snapshot=nav_snapshot,
                category=category,
                db_aum_crore=db_aum_crore,
                amfi_monthly_aum=amc_scheme_aum or amfi_scheme_aum or amfi_monthly_aum,
                investor_units=None,
                investor_units_error=None,
                nav_history_points=None,
            )
            if db_error:
                response["db_lookup_warning"] = db_error
            results.append(response)

            if enable_db_updates:
                ok, update_error = _persist_aum_to_dynamodb(amfi_service, nav_snapshot.scheme_code, response)
                if not ok and update_error:
                    response["db_aum_update_warning"] = update_error

        output_payload = {
            "total_schemes_processed": len(results),
            "generated_at": dt.datetime.now(dt.UTC).isoformat(),
            "fund_rows_source": row_source,
            "data": results,
        }
        if db_update_warning:
            output_payload["db_update_warning"] = db_update_warning
        if db_scan_warning:
            output_payload["db_scan_warning"] = db_scan_warning
        if args.output_file:
            with open(args.output_file, "w", encoding="utf-8") as f:
                json.dump(output_payload, f, indent=2)
            print(json.dumps({"status": "ok", "output_file": args.output_file, "total_schemes": len(results)}, indent=2))
        else:
            print(json.dumps(output_payload, indent=2))
        return 0

    db_fund, db_error = get_db_fund_once(amfi_service, args.scheme_code)
    nav_snapshot = get_latest_nav(amfi_service, args.scheme_code, db_fund)
    if not nav_snapshot:
        print(
            json.dumps(
                {
                    "error": "Could not fetch latest NAV from backend DB or MFAPI.",
                    "scheme_code": args.scheme_code,
                },
                indent=2,
            )
        )
        return 1

    db_fund = db_fund or {}
    db_aum_crore = _safe_float(db_fund.get("aum"))
    mfapi_meta = fetch_mfapi_meta(args.scheme_code)
    scheme_category = mfapi_meta.get("scheme_category")
    fund_house = mfapi_meta.get("fund_house") or (db_fund.get("amc_name") if db_fund else None) or ""
    category = get_category_from_data(amfi_service, db_fund, nav_snapshot.scheme_name, scheme_category)
    amfi_scheme_aum = None
    amfi_monthly_aum = None
    amc_scheme_aum = None
    if db_aum_crore is None:
        amc_scheme_aum = get_amc_scheme_aum_snapshot(nav_snapshot.scheme_name or "", fund_house)
    if db_aum_crore is None and amc_scheme_aum is None:
        amfi_scheme_aum = get_amfi_scheme_aum_snapshot(nav_snapshot.scheme_name or "", fund_house)
    if db_aum_crore is None and amc_scheme_aum is None and amfi_scheme_aum is None:
        amfi_monthly_aum = get_amfi_monthly_aum_snapshot(category)

    investor_units = None
    investor_units_error = None
    if args.transactions_file:
        investor_units, investor_units_error = _calculate_units_from_transactions(args.transactions_file)

    nav_history_points = None
    if args.include_nav_history_count:
        nav_history = amfi_service.fetch_nav_timeseries(args.scheme_code)
        nav_history_points = len(nav_history)

    response = build_response(
        nav_snapshot=nav_snapshot,
        category=category,
        db_aum_crore=db_aum_crore,
        amfi_monthly_aum=amc_scheme_aum or amfi_scheme_aum or amfi_monthly_aum,
        investor_units=investor_units,
        investor_units_error=investor_units_error,
        nav_history_points=nav_history_points,
    )
    if db_error:
        response["db_lookup_warning"] = db_error

    print(json.dumps(response, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
