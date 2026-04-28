import sys
from pathlib import Path


def main():
    backend_root = Path(__file__).resolve().parent
    sys.path.insert(0, str(backend_root))

    from services.amfi_service import AmfiService

    service = AmfiService.__new__(AmfiService)

    equity_master = {
        "category_averages": {
            "pe_ratio": 21.5,
            "pb_ratio": 3.2,
            "price_to_sales": 2.8,
            "price_to_cash_flow": 14.1,
            "dividend_yield": 1.1,
            "sales_growth": 9.4,
        }
    }
    stale_zero_metrics = {
        "pe_ratio": 0.0,
        "pb_ratio": 0.0,
        "price_to_sales": 0.0,
        "price_to_cash_flow": 0.0,
        "dividend_yield": 0.0,
        "sales_growth": 0.0,
    }

    equity_result = service._resolve_portfolio_fundamentals(
        equity_master,
        stale_zero_metrics,
        "Large Cap",
    )
    debt_result = service._resolve_portfolio_fundamentals(
        {},
        {},
        "Corporate Bond Fund",
    )

    print("EQUITY RESULT")
    for key, value in equity_result.items():
        print(f"{key}: {value}")

    print("\nDEBT RESULT")
    for key, value in debt_result.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
