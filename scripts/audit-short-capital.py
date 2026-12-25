"""Audit issued shares used in Hong Kong short position reports."""
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlencode
import runpy
import time

hkex = runpy.run_path(str(Path(__file__).with_name("hkex-share-capital.py")))


def scan(client, table, fields, order, **where):
    offset = 0
    while True:
        query = urlencode(dict(select=fields, order=order, limit=1000, offset=offset, **where))
        for attempt in range(4):
            try:
                page = client.request("GET", f"{table}?{query}")
                break
            except (RuntimeError, OSError):
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)
        if not page:
            break
        yield from page
        offset += len(page)


def main():
    client = hkex["SupabaseRest"]()
    by_code = defaultdict(list)
    for row in scan(client, "hk_issued_shares_official",
                    "stock_code,effective_date,share_class,issued_shares_ex_treasury,source_priority,document_id",
                    "stock_code,effective_date,share_class"):
        by_code[row["stock_code"]].append(row)
    rows = [r for group in by_code.values() for r in group]
    print("::notice::HKEX", len(rows), len(by_code), Counter((r["source_priority"], r["share_class"][:40]) for r in rows).most_common(20))
    changes = []
    for code, history in by_code.items():
        for a,b in zip(history, history[1:]):
            if abs(b["issued_shares_ex_treasury"]/a["issued_shares_ex_treasury"] - 1) > .05:
                changes.append((code, a["source_priority"], b["source_priority"]))
    print("::notice::Over 5% changes",len(changes),Counter((a,b) for _,a,b in changes),Counter(c for c,_,_ in changes).most_common(30))
    for code in ("02359","01276","02476","01347","02899"):
        print("::notice::HKEX",code,[(r["document_id"],r["share_class"][:24],r["issued_shares_ex_treasury"]) for r in by_code[code][-7:]])
    counts = Counter()
    dates = set()
    for row in scan(client, "hk_short_positions_weekly", "report_date,stock_code,ratio_quality",
                    "stock_code,report_date"):
        counts[row["ratio_quality"]] += 1
        dates.add(row["report_date"])
    print("::notice::SFC",min(dates),max(dates),len(dates),counts)


if __name__ == "__main__":
    main()
