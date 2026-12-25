"""Backfill missing recent disclosures and check weekly ratios against as-of HKEX shares."""
from bisect import bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import json
import runpy
import sys

audit = runpy.run_path(str(Path(__file__).with_name("audit-short-capital.py")))
hkex = audit["hkex"]
scan = audit["scan"]


def replenish(client, history, snapshot):
    latest = date.fromisoformat(snapshot["asOf"])
    start = (latest - timedelta(days=45)).replace(day=1)
    prev_month = (latest.replace(day=1) - timedelta(days=1)).isoformat()
    targets = [code.zfill(5) for code, row in snapshot["byCode"].items()
               if not history.get(code.zfill(5)) or history[code.zfill(5)][-1]["effective_date"] < prev_month]
    def backfill(code):
        try:
            return hkex["process"](client, code, start, date.today(), .2, False)[0]
        except Exception as error:
            print(code, type(error).__name__)
            return 0
    with ThreadPoolExecutor(5) as pool:
        counts = list(pool.map(backfill, targets))
    for group in audit["batches"]([c for c,n in zip(targets, counts) if n], 10):
        client.rpc("refresh_hk_holding_ratios", {"p_stock_codes":group})
    print("::notice::Recent HKEX backfill", len(targets), "codes,",sum(counts),"balances",flush=True)


def expected(record, history):
    rows, dates = history
    i = bisect_right(dates, record["report_date"])
    if not i:
        return None
    return rows[i-1]


def check(record, capital):
    if capital is None:
        return "orphan" if record["ratio_quality"] == "official" else record["ratio_quality"]
    shares = capital["issued_shares_ex_treasury"]
    pct = (Decimal(record["short_shares"]) * 100 / shares).quantize(Decimal(".00000001"), rounding=ROUND_HALF_UP)
    if record["issued_shares"] != shares or record["ratio_quality"] != "official":
        return "denominator"
    if Decimal(str(record["short_ratio_pct"])) != pct:
        return "ratio"
    return "official"


def verify(client, history, apply):
    indexed = {code:(group,[r["effective_date"] for r in group]) for code,group in history.items()}
    def partition(n):
        bounds = f"(stock_code.gte.{n*1000:05},stock_code.lt.{(n+1)*1000:05})"
        return list(scan(client,"hk_short_positions_weekly",
                         "stock_code,report_date,short_shares,issued_shares,ratio_quality,short_ratio_pct",
                         "stock_code,report_date", **{"and":bounds}))
    # Separate the busiest code ranges, including ETF and secondary counters.
    def collect():
        with ThreadPoolExecutor(5) as pool:
            for group in pool.map(partition, range(10)):
                yield from group
        yield from scan(client,"hk_short_positions_weekly",
                        "stock_code,report_date,short_shares,issued_shares,ratio_quality,short_ratio_pct",
                        "stock_code,report_date",stock_code="gte.10000")

    stats, dates, retry = Counter(),set(),set()
    details = defaultdict(list)
    for r in collect():
        dates.add(r["report_date"])
        code = r["stock_code"]
        cap = expected(r, indexed.get(code, ([],[])))
        kind = check(r, cap)
        stats[kind] += 1
        if kind in ("denominator","ratio","orphan"):
            retry.add(code)
            details[kind].append((code,r["report_date"]))
    print("::notice::SFC checked",sum(stats.values()),"rows",len(dates),"reports",min(dates),max(dates),stats,
          {k:v[:5] for k,v in details.items()},flush=True)
    if retry and apply:
        for group in audit["batches"](sorted(retry), 10):
            client.rpc("refresh_hk_holding_ratios", {"p_stock_codes":group})
        return verify(client,history,False)
    if retry:
        raise RuntimeError("Discrepancy in official short ratio history")


if __name__ == "__main__":
    client = hkex["SupabaseRest"]()
    history = audit["capital_history"](client)
    if "--fill" in sys.argv:
        snapshot = json.loads(hkex["UNIVERSE_FILE"].read_text())["shortPositions"]
        replenish(client,history,snapshot)
        history = audit["capital_history"](client)
    verify(client,history,"--fill" in sys.argv)
