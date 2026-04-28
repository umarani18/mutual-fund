import argparse
import asyncio
import json
import sys
from pathlib import Path


def _json_default(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return str(value)


async def build_details_payload(identifier: str):
    backend_root = Path(__file__).resolve().parent
    sys.path.insert(0, str(backend_root))

    import main as app_main
    from fastapi import HTTPException
    from services.amfi_service import AmfiService

    if not app_main.amfi_service:
        app_main.amfi_service = AmfiService()

    amfi_service = app_main.amfi_service

    resolved_code = amfi_service.resolve_fund_code_by_identifier(identifier)
    if not resolved_code:
        raise HTTPException(status_code=404, detail=f"Could not find fund with code or name: {identifier}")

    master = amfi_service.get_fund_master(resolved_code)
    if not master:
        master = amfi_service.get_fund_master_fallback(resolved_code)
    if not master:
        raise HTTPException(status_code=404, detail="Fund record not found.")

    category_name = master.get("category") or "Other"
    cat_averages = master.get("category_averages")
    if not cat_averages and category_name:
        cat_averages = amfi_service.get_category_averages(category_name)
        if cat_averages:
            master["category_averages"] = cat_averages

    resolved_fundamentals = amfi_service._resolve_portfolio_fundamentals(
        master=master,
        computed_metrics={},
        category_hint=category_name,
    )

    fund_metrics = {
        "cagr": master.get("cagr"),
        "sharpe": master.get("sharpe"),
        "std_dev": master.get("std_dev"),
        "max_drawdown": master.get("max_drawdown"),
        "consistency_score": master.get("consistency_score"),
        "alpha": master.get("alpha"),
        "beta": master.get("beta"),
        "sortino": master.get("sortino"),
        "downside_risk": master.get("downside_risk"),
        "rolling_return_1y_avg": master.get("rolling_return_1y_avg"),
        "inception_date": master.get("inception_date"),
        "calendar_returns": master.get("calendar_returns", []),
        "return_1w": master.get("return_1w"),
        "return_1m": master.get("return_1m"),
        "return_3m": master.get("return_3m"),
        "return_6m": master.get("return_6m"),
        "return_ytd": master.get("return_ytd"),
        "expense_ratio": master.get("expense_ratio"),
        "portfolio_turnover": master.get("portfolio_turnover"),
        "pe_ratio": resolved_fundamentals.get("pe_ratio"),
        "pb_ratio": resolved_fundamentals.get("pb_ratio"),
        "price_to_sales": resolved_fundamentals.get("price_to_sales"),
        "price_to_cash_flow": resolved_fundamentals.get("price_to_cash_flow"),
        "dividend_yield": resolved_fundamentals.get("dividend_yield"),
        "sales_growth": resolved_fundamentals.get("sales_growth"),
    }

    for y in range(1, 11):
        fund_metrics[f"return_{y}y"] = master.get(f"return_{y}y")
        fund_metrics[f"return_{y}y_abs"] = master.get(f"return_{y}y_abs")

    fund_master = {
        "scheme_code": master.get("scheme_code"),
        "scheme_name": master.get("scheme_name"),
        "fund_house": master.get("amc_name") or "Asset Management Co",
        "category": category_name,
        "sub_category": master.get("fund_type") or master.get("scheme_type") or "Standard",
        "nav": master.get("nav"),
        "nav_date": master.get("nav_date"),
        "isin_growth": master.get("isin_growth"),
        "isin_div_reinvest": master.get("isin_div_reinvest"),
        "fund_manager": master.get("fund_manager") or "Institutional Team",
        "launch_date": master.get("inception_date"),
        "benchmark": master.get("benchmark") or "NIFTY 50 Total Return Index",
        "min_sip": master.get("min_sip") or 500,
        "risk_level": (master.get("risk_profile") or "Moderate").title(),
        "expense_ratio": master.get("expense_ratio"),
        "portfolio_turnover": master.get("portfolio_turnover"),
        "aum": master.get("aum"),
        "aum_date": master.get("aum_date"),
        "aum_source": master.get("aum_source"),
    }

    peers = amfi_service.get_peer_comparison(fund_master["category"], limit=10)

    return {
        "status": "success",
        "fund_master": fund_master,
        "fund_metrics": fund_metrics,
        "category_averages": cat_averages,
        "peers": peers,
    }


def main():
    parser = argparse.ArgumentParser(description="Print details page payload without nav history.")
    parser.add_argument("identifier", help="Scheme code or fund name")
    args = parser.parse_args()

    payload = asyncio.run(build_details_payload(args.identifier))
    print(json.dumps(payload, indent=2, default=_json_default))


if __name__ == "__main__":
    main()
