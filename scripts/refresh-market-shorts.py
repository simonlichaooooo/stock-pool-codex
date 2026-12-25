"""Catch up SFC reports and refresh denominators before building the public snapshot."""
from __future__ import annotations

import importlib.util
import json
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path

spec = importlib.util.spec_from_file_location("ingest", Path(__file__).with_name("market-data-ingest.py"))
ingest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ingest)


def refresh(client, snapshot, today):
    published = snapshot["marketOverview"]["scopes"]["all"]["metrics"]["short"]["asOf"]
    start = date.fromisoformat(published) + timedelta(days=1)
    latest = max(day for day, _ in ingest.sfc_csv_links() if day <= today)
    if latest < start - timedelta(days=1):
        raise RuntimeError(f"SFC feed is behind the published report {published}")
    if latest >= start:
        ingest.ingest_short_positions(client, start, latest, latest_only=False, pause=0.2)

    # The long HKEX filing job can time out before it reaches its ratio step.
    # Reuse the historical denominator RPC independently, in small transactions.
    codes = sorted({ingest.normalize_code(member["code"])
                    for scope in snapshot["constituents"]["indexes"].values()
                    for member in scope["members"]})
    updated = 0
    for offset in range(0, len(codes), 10):
        for attempt in range(3):
            try:
                result = client.rpc("refresh_hk_holding_ratios", {"p_stock_codes": codes[offset:offset + 10]})
                updated += result["short_updated"]
                break
            except (RuntimeError, OSError):
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)
        if offset % 100 == 0:
            print(f"Refreshed {min(offset + 10, len(codes))}/{len(codes)} stocks", flush=True)
    print(f"SFC as of {latest}, refreshed {updated} short position ratios")
    return latest


if __name__ == "__main__":
    snapshot = json.loads(Path(ingest.MARKET_INSIGHTS_FILE).read_text(encoding="utf-8"))
    latest = refresh(ingest.SupabaseRest(), snapshot, datetime.now(ingest.HONG_KONG_TZ).date())
    if os.getenv("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as output:
            print(f"SFC_EXPECTED_DATE={latest}", file=output)
