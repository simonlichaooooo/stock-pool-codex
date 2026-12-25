"""Catch up SFC reports and refresh denominators before building the public snapshot."""
from __future__ import annotations

import argparse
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

    refresh_ratios(client, snapshot)
    print(f"SFC as of {latest}")
    return latest


def refresh_ratios(client, snapshot, additional_codes=()):
    # The long HKEX filing job can time out before it reaches its ratio step.
    # Reuse the historical denominator RPC independently, in small transactions.
    codes = sorted(set(additional_codes) | {ingest.normalize_code(member["code"])
                    for scope in snapshot["constituents"]["indexes"].values()
                    for member in scope["members"]})
    updated = connect_updated = 0
    for offset in range(0, len(codes), 10):
        for attempt in range(3):
            try:
                result = client.rpc("refresh_hk_holding_ratios", {"p_stock_codes": codes[offset:offset + 10]})
                updated += result["short_updated"]
                connect_updated += result.get("connect_updated", 0)
                break
            except (RuntimeError, OSError):
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)
        if offset % 100 == 0:
            print(f"Refreshed {min(offset + 10, len(codes))}/{len(codes)} stocks", flush=True)
    print(f"Refreshed {updated} short position ratios, {connect_updated} Stock Connect ratios")


def refresh_connect(client, snapshot):
    # Include new listings that are not in yesterday's snapshot yet.
    table = "hk_stock_connect_holdings_daily"
    query = "completeness=eq.official_aggregate&total_holding_shares=gt.0"
    latest = client._request("GET", f"{table}?{query}&select=holding_date&order=holding_date.desc&limit=1")[0]["holding_date"]
    codes = set()
    while True:
        rows = client._request("GET", f"{table}?{query}&holding_date=eq.{latest}&select=stock_code"
                              f"&order=stock_code.asc&limit=500&offset={len(codes)}")
        codes.update(row["stock_code"] for row in rows)
        if len(rows) < 500:
            break
    if latest < snapshot["stockConnect"]["asOf"] or len(codes) < 500:
        raise RuntimeError(f"Incomplete Stock Connect holdings for {latest}")
    refresh_ratios(client, snapshot, codes)



def repair_connect_gaps(client, snapshot):
    """Fill missing weekdays in the last four months, without relabeling holidays."""
    latest = date.fromisoformat(snapshot["stockConnect"]["asOf"])
    counts = {r["date"]: r["holdings"] for r in snapshot["stockConnect"].get("recentCoverage", [])}
    missing = []
    for day in ingest.date_range(latest - timedelta(days=120), latest):
        key = day.isoformat()
        if day.weekday() >= 5 or counts.get(key, 0) >= 500:
            continue
        # Probe dates outside the previous snapshot window or already repaired.
        existing = client._request("GET", f"hk_stock_connect_holdings_daily?holding_date=eq.{key}"
                                  "&completeness=eq.official_aggregate&select=stock_code&limit=500")
        if len(existing) < 500:
            missing.append(day)
    if not missing:
        print("No outstanding Stock Connect dates")
        return
    session = ingest.HkexSouthboundSession()
    affected = set()
    for day in missing:
        actual, records = session.fetch(day)
        if actual != day:
            print(f"No distinct HKEX report for {day}: source returned {actual}")
            continue
        holdings, securities, _ = ingest.hkex_stock_connect_rows(day, records)
        client.upsert("market_securities", securities, "stock_code")
        client.upsert("hk_stock_connect_holdings_daily", holdings, "stock_code,holding_date")
        affected.update(records)
        print(f"Backfilled {day}: {len(holdings)} official holdings", flush=True)
    if affected:
        refresh_ratios(client, snapshot, affected)


if __name__ == "__main__":
    snapshot = json.loads(Path(ingest.MARKET_INSIGHTS_FILE).read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser()
    parser.add_argument("--connect-only", action="store_true")
    parser.add_argument("--repair-connect-gaps", action="store_true")
    args = parser.parse_args()
    client = ingest.SupabaseRest()
    if args.repair_connect_gaps:
        repair_connect_gaps(client, snapshot)
    elif args.connect_only:
        refresh_connect(client, snapshot)
    else:
        latest = refresh(client, snapshot, datetime.now(ingest.HONG_KONG_TZ).date())
        if os.getenv("GITHUB_ENV"):
            with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as output:
                print(f"SFC_EXPECTED_DATE={latest}", file=output)
