"""
Simple local runner for the scheduled sync Lambda handlers.

Usage:
    python run_sync_handlers.py
    python run_sync_handlers.py primary
    python run_sync_handlers.py secondary
"""
import sys
import time
from datetime import datetime

from cron_handler import handler as primary_handler
from cron_handler_secondary import handler as secondary_handler
from cron_handler_tertiary import handler as tertiary_handler


def invoke(name, fn):
    print("\n" + "=" * 80)
    print(f"Running {name} handler")
    print("=" * 80)

    started_at = datetime.utcnow()
    start = time.perf_counter()

    try:
        result = fn({"source": "local-test", "handler": name}, {})
        status = "success"
    except Exception as exc:
        result = {"status": "error", "message": str(exc)}
        status = "error"

    elapsed = time.perf_counter() - start
    finished_at = datetime.utcnow()

    print(f"Started UTC : {started_at.isoformat()}")
    print(f"Finished UTC: {finished_at.isoformat()}")
    print(f"Elapsed     : {elapsed:.2f} seconds ({elapsed / 60:.2f} minutes)")
    print(f"Status      : {status}")
    print("Result      :")
    print(result)

    return {"name": name, "elapsed_seconds": elapsed, "result": result, "status": status}


def main():
    mode = (sys.argv[1].strip().lower() if len(sys.argv) > 1 else "all")

    handlers = {
        "primary": ("primary", primary_handler),
        "secondary": ("secondary", secondary_handler),
        "tertiary": ("tertiary", tertiary_handler),
        "all": None,
        "both": None,
    }

    if mode not in handlers:
        print("Invalid option. Use: primary, secondary, tertiary, all, or both")
        sys.exit(1)

    results = []
    if mode in {"all", "both"}:
        results.append(invoke("primary", primary_handler))
        results.append(invoke("secondary", secondary_handler))
        results.append(invoke("tertiary", tertiary_handler))
    else:
        name, fn = handlers[mode]
        results.append(invoke(name, fn))

    print("\n" + "=" * 80)
    print("Summary")
    print("=" * 80)
    for item in results:
        print(
            f"{item['name']}: {item['elapsed_seconds']:.2f}s "
            f"({item['elapsed_seconds'] / 60:.2f}m) | status={item['status']}"
        )


if __name__ == "__main__":
    main()
