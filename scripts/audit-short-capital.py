"""Audit issued shares used in Hong Kong short position reports."""
from concurrent.futures import ThreadPoolExecutor
import re
import sys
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
        if len(page) < 1000:
            break



def capital_history(client):
    grouped = defaultdict(list)
    for row in scan(client, "hk_issued_shares_official",
                    "stock_code,effective_date,share_class,issued_shares_ex_treasury,source_priority,document_id,parser_version,release_at",
                    "stock_code,effective_date,source_priority,release_at,share_class"):
        grouped[row["stock_code"]].append(row)
    return grouped


def candidates(history):
    """Review new-format forms and outliers, never delete based on size."""
    ids = set()
    for group in history.values():
        for i, row in enumerate(group):
            if row["share_class"] == "listed shares":
                ids.add(row["document_id"])
            if i and abs(row["issued_shares_ex_treasury"]/group[i-1]["issued_shares_ex_treasury"] - 1) > .05:
                ids.update(r["document_id"] for r in group[i-1:i+1] if r["source_priority"] == 100)
    return ids


def replay(filing):
    url = filing["source_url"]
    if not re.fullmatch(r"https://www1.hkexnews.hk/listedco/listconews/sehk/\d{4}/\d{4}/\d+\.pdf", url):
        return "url", []
    code = filing["stock_code"]
    try:
        text = hkex["pdf_text"](hkex["request_bytes"](url, timeout=25, attempts=3))
        monthly = filing["filing_type"] == "monthly_return"
        try:
            rows = hkex["parse_capital"](text, code, monthly)
        except LookupError as error:
            # Only retire positively identified non-HK/combined records. A
            # malformed extraction or a network error is not evidence.
            if str(error) in ("combined exchange balance", "not listed in HK"):
                return "excluded", []
            if (hkex["MODERN_FORM"].search(text)
                    and re.search(r"Stock code \(if listed\)\s+--\s+Listed on the exchange\s+No", text, re.I)
                    and not re.search(r"Listed on the exchange\s+Yes", text, re.I)):
                return "excluded", []
            return "unmatched", []
        for row in rows:
            row.update({k:filing[k] for k in ("stock_code","document_id","release_at","source_url")})
            row.update(source_type="hkex_" + filing["filing_type"], source_priority=80 if monthly else 100,
                       effective_date=row["effective_date"].isoformat(), parser_version=hkex["PARSER_VERSION"])
            if row["effective_date"].replace("-", "") > filing["document_id"][:8]:
                return "future", []
        return "parsed", rows
    except ValueError as error:
        return str(error)[:60], []
    except Exception as error:
        return type(error).__name__, []


def batches(rows, size):
    for start in range(0, len(rows), size):
        yield rows[start:start+size]


def repair(client, history, headers_only=False):
    ids = candidates(history) if not headers_only else {
        r["document_id"] for group in history.values() for r in group
        if r["share_class"] == "listed shares" and r["document_id"] >= "20261101"
    }
    old = {r["document_id"]:r for group in history.values() for r in group}
    filings = {}
    for group in batches(sorted(ids), 80):
        for f in scan(client, "hkex_share_capital_filings", "*", "document_id",
                      document_id="in.(" + ",".join(group) + ")"):
            filings[f["document_id"]] = f
    if not headers_only:
        for f in scan(client, "hkex_share_capital_filings", "*", "document_id", release_at="gte.2026-11-01",
                      parser_version="eq.hkex-share-capital-v1"):
            if f["parse_status"] != "parsed" or f["document_id"] >= "20261201":
                filings[f["document_id"]] = f
    work = [f for f in filings.values() if f["parser_version"] == "hkex-share-capital-v1"]
    print("::notice::Filings for review", len(work), flush=True)
    results, unresolved = Counter(), []
    changed, retired, updates, statuses = set(), [], {}, []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for f, (status, rows) in zip(work, pool.map(replay, work)):
            doc, code = f["document_id"], f["stock_code"]
            results[status] += 1
            if status not in ("parsed", "excluded"):
                if doc in old or f["filing_type"] == "monthly_return":
                    unresolved.append((code, doc, status))
                continue
            if doc in old and old[doc]["stock_code"] != code:
                raise RuntimeError("Filing code mismatch")
            if doc in old and status == "parsed" and len(rows) == 1 and all(
                    rows[0][k] == old[doc][k] for k in ("effective_date","share_class","issued_shares_ex_treasury")):
                continue
            if doc in old:
                retired.append(doc)
            if doc in old or rows:
                changed.add(code)
            f.update(parse_status="parsed" if rows else "no_listed_class", parser_version=hkex["PARSER_VERSION"],
                     parse_error=None if rows else "Non-HK or combined share balance")
            statuses.append(f)
            for r in rows:
                key = (code, r["effective_date"], r["share_class"])
                if key not in updates or priority(r) > priority(updates[key]):
                    updates[key] = r
    print("::notice::Review",results,"unresolved",len(unresolved),sorted(unresolved)[:20],flush=True)
    print("::notice::Corrections",len(retired),"obsolete balances,",len(updates),"balances,",len(changed),"codes",flush=True)
    if not APPLY:
        return
    # Insert corrected balances before retiring only superseded v1 derivatives.
    # Keep source documents, audit metadata and raw SFC positions intact.
    existing = {(c,r["effective_date"],r["share_class"]):r for c,group in history.items() for r in group}
    writes = [row for k,row in updates.items() if k not in existing or existing[k]["document_id"] in retired
              or priority(row) >= priority(existing[k])]
    for group in batches(writes, 150):
        client.upsert("hk_issued_shares_official", group, "stock_code,effective_date,share_class")
    for group in batches(retired, 60):
        if not all(re.fullmatch(r"\d+", doc) for doc in group):
            raise ValueError("unexpected document id")
        client.request("DELETE", "hk_issued_shares_official?parser_version=eq.hkex-share-capital-v1"
                       "&document_id=in.(" + ",".join(group) + ")", prefer="return=minimal")
    # The SQL priority trigger can retain an obsolete next-day row over a
    # corrected monthly record until that v1 derivative has been retired.
    blocked = [r for r in writes if r["source_priority"] == 80 and
               existing.get((r["stock_code"],r["effective_date"],r["share_class"]),{}).get("source_priority") == 100]
    for group in batches(blocked, 150):
        client.upsert("hk_issued_shares_official", group, "stock_code,effective_date,share_class")
    for group in batches(statuses, 150):
        client.upsert("hkex_share_capital_filings", group, "document_id")
    refreshed = Counter()
    for group in batches(sorted(changed), 10):
        refreshed.update(client.rpc("refresh_hk_holding_ratios", {"p_stock_codes":group}))
    print("::notice::Recalculated", refreshed, flush=True)


def priority(row):
    return row["source_priority"],row["release_at"],row["document_id"]


if __name__ == "__main__":
    client = hkex["SupabaseRest"]()
    APPLY = "--apply" in sys.argv
    narrow = "--headers-only" in sys.argv
    if narrow:
        pending = client.request("GET", "hk_issued_shares_official?select=stock_code&limit=1"
                                 "&parser_version=eq.hkex-share-capital-v1&document_id=gte.20261101"
                                 "&share_class=eq.listed%20shares")
    else:
        pending = True
    if pending:
        repair(client, capital_history(client), narrow)
