import argparse
import json
import os

import requests


DEFAULT_API_BASE = "https://3sl97g6wna.execute-api.ap-south-1.amazonaws.com/prod"


def main():
    parser = argparse.ArgumentParser(description="Call deployed fund-metrics API and print fundamentals.")
    parser.add_argument("identifier", help="Scheme code or fund name")
    parser.add_argument(
        "--api-base",
        default=os.getenv("FINCHAT_API_BASE", DEFAULT_API_BASE),
        help="Base API URL",
    )
    parser.add_argument(
        "--token",
        default=os.getenv("FINCHAT_API_TOKEN"),
        help="Bearer token if required",
    )
    args = parser.parse_args()

    url = f"{args.api_base}/api/v1/fund-metrics/{requests.utils.quote(args.identifier, safe='')}"
    headers = {"Content-Type": "application/json"}
    if args.token:
        headers["Authorization"] = f"Bearer {args.token}"

    response = requests.get(url, headers=headers, timeout=30)
    print(f"STATUS: {response.status_code}")

    try:
        payload = response.json()
    except Exception:
        print(response.text)
        raise

    if response.status_code != 200:
        print(json.dumps(payload, indent=2))
        return

    metrics = payload.get("fund_metrics", {})
    category_averages = payload.get("category_averages", {})

    result = {
        "scheme_name": payload.get("fund_master", {}).get("scheme_name"),
        "fund": {
            "pe_ratio": metrics.get("pe_ratio"),
            "pb_ratio": metrics.get("pb_ratio"),
            "price_to_sales": metrics.get("price_to_sales"),
            "price_to_cash_flow": metrics.get("price_to_cash_flow"),
            "dividend_yield": metrics.get("dividend_yield"),
            "sales_growth": metrics.get("sales_growth"),
        },
        "category_averages": {
            "pe_ratio": category_averages.get("pe_ratio"),
            "pb_ratio": category_averages.get("pb_ratio"),
            "price_to_sales": category_averages.get("price_to_sales"),
            "price_to_cash_flow": category_averages.get("price_to_cash_flow"),
            "dividend_yield": category_averages.get("dividend_yield"),
            "sales_growth": category_averages.get("sales_growth"),
        },
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
