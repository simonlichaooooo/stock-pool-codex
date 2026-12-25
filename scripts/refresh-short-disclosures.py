"""Catch movements filed between the SFC report date and its publication."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
import runpy

audit = runpy.run_path(str(Path(__file__).with_name("audit-short-capital.py")))
hkex = audit["hkex"]
scan = audit["scan"]


def refresh(client):
    table = "hk_short_positions_weekly"
    day = client.request("GET", f"{table}?select=report_date&order=report_date.desc&limit=1")[0]["report_date"]
    # A legacy "listed shares" row may be an FF304 listed unit return.
    # Only accept it after checking the original disclosure again.
    for row in scan(client, "hk_issued_shares_official", "*", "stock_code,effective_date",
                    share_class="eq.listed shares", parser_version="eq.hkex-share-capital-v1",
                    effective_date="gte." + (date.fromisoformat(day) - hkex["timedelta"](days=105)).isoformat()):
        status, balances = audit["replay"]({**row, "filing_type":row["source_type"].removeprefix("hkex_")})
        if status == "parsed" and len(balances) == 1 and all(
                row[k] == balances[0][k] for k in ("share_class","effective_date","issued_shares","treasury_shares")):
            client.upsert("hk_issued_shares_official", balances, "stock_code,effective_date,share_class")
    universe = set(hkex["universe_codes"]())
    codes = sorted(r["stock_code"] for r in scan(client,table,"stock_code","stock_code",report_date="eq."+day)
                   if r["stock_code"] in universe)
    end = datetime.now(hkex["HK_TZ"]).date()
    start = date.fromisoformat(day)
    if not codes or start > end:
        raise ValueError("Invalid SFC report")
    def visit(code):
        try:
            return hkex["process"](client,code,start,end,.15,False)[0]
        except Exception as exc:
            print("HKEX lookup unavailable", code, type(exc).__name__)
            return None
    with ThreadPoolExecutor(max_workers=5) as pool:
        counts = list(pool.map(visit,codes))
    # Also refresh stocks whose filings were already imported by another job.
    changed = 0
    for group in audit["batches"](codes,10):
        changed += client.rpc("refresh_hk_holding_ratios", {"p_stock_codes":group})["short_updated"]
    print("::notice::SFC", day, "tracked",len(codes),"lookup failures",counts.count(None),
          "new balances",sum(n or 0 for n in counts),"updated ratios",changed)
    if counts.count(None) > len(codes) * .1:
        raise RuntimeError("HKEX late-disclosure check incomplete")


if __name__ == "__main__":
    refresh(hkex["SupabaseRest"]())
