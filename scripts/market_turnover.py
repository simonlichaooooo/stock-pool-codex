"""Publish HK turnover expansion independently of the weekly insight jobs."""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
HISTORY = DATA / "market-turnover-history.json"
SUMMARY = DATA / "market-turnover.json"
HK = timezone(timedelta(hours=8))
WINDOWS = (3, 5, 10, 30)
HISTORY_DAYS = 2 * max(WINDOWS)
KLINE = "https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param=hk"
QUOTES = "https://qt.gtimg.cn/q="
REPORT = "https://www.hkex.com.hk/eng/stat/smstat/dayquot/d{}e.htm"


def download(url, limit=None, headers=None):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=headers or {})
            with urllib.request.urlopen(req, timeout=25) as response:
                return response.read(limit)
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def candles(symbol):
    payload = json.loads(download(KLINE + symbol + f",day,,,{HISTORY_DAYS + 20}"))
    return payload["data"]["hk" + symbol]["day"]


def trading_days(now):
    cutoff = now.date() - timedelta(days=int(now.hour < 17))
    days = sorted({date.fromisoformat(x[0]) for x in candles("HSI") if x[0] <= cutoff.isoformat()})[-HISTORY_DAYS:]
    if len(days) != HISTORY_DAYS or (cutoff - days[-1]).days > 6:
        raise ValueError("Missing or stale HSI calendar")
    # A second calendar catches a delayed index feed even if quotes also lag.
    if os.getenv("GITHUB_ACTIONS"):
        import exchange_calendars as xc
        exchange = xc.get_calendar("XHKG")
        expected = exchange.date_to_session(cutoff.isoformat(), direction="previous").date()
        if days[-1] < expected:
            raise ValueError(f"HSI stops at {days[-1]}, expected {expected}")
    return [d.isoformat() for d in days]


def volumes(text, day):
    stamp = date.fromisoformat(day).strftime("%d %b %Y").upper()
    if not re.search(r"DATE:\s*0?" + stamp.lstrip("0") + r"\b", text[:4000]):
        raise ValueError(f"Unexpected HKEX date for {day}")
    section = text.split('name = "quotations"', 1)[1].split('name = "sales_all"', 1)[0]
    section = re.sub(r"<[^>]*>", "", section)
    result = {}
    for code, fields in re.findall(r"^[* ] *(\d{1,5})[ #].{1,25}? +(?:HKD|CNY|USD) +([^\r\n]+)", section, re.M):
        parts = fields.split()
        if fields.strip() in ("TRADING SUSPENDED", "TRADING HALTED"):
            volume = 0
        elif len(parts) == 4 and re.fullmatch(r"-|[\d,]+", parts[-1]):
            volume = int(parts[-1].replace(",", "").replace("-", "0"))
        else:
            continue
        result[code.zfill(5)] = volume
    if "09999" not in result or len(result) < 2000:
        raise ValueError(f"Truncated HKEX report for {day}")
    # Parallel counters after STAR SHINE's split, both in new shares.
    if "2026-11-23" <= day <= "2027-01-31" and "02963" in result and "2963 STAR SHINE" in section:
        result["01440"] = result.get("01440", 0) + result["02963"]
    return result


def daily_report(day):
    url = REPORT.format(day[2:].replace("-", ""))
    try:
        return volumes(download(url, 1200000).decode("latin1"), day)
    except (OSError, ValueError, IndexError):
        print(f"::warning::Missing HKEX report {day}, checking closing quotes")
        return {}


def quotes(codes):
    data = download(QUOTES + ",".join("hk" + c for c in codes)).decode("gb18030", errors="replace")
    return {code: fields.split("~") for code, fields in re.findall(r'v_hk(\d{5})="([^"]+)"', data)}


def valid_quote(row, code, day):
    # Field 69 is total company capital, field 70 is the HK counter only.
    return (row and len(row) > 70 and row[2] == code and row[30][:10].replace("/", "-") == day
            and re.fullmatch(r"\d+(?:\.\d+)?", row[69]) and Decimal(row[69]) > 0)


def disclosure_history(start):
    """Only public share counts. Never substitute the H-class count for A+H capital."""
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not key:
        return {}
    since = (date.fromisoformat(start) - timedelta(days=40)).isoformat()
    url = (os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1/hk_issued_shares_official"
           "?select=stock_code,effective_date,issued_shares&order=stock_code,effective_date,source_priority,share_class"
           f"&effective_date=gte.{since}&limit=1000")
    result = {}
    offset = 0
    while True:
        rows = json.loads(download(url + f"&offset={offset}", headers={"apikey": key, "Authorization": "Bearer " + key}))
        for row in rows:
            result.setdefault(row["stock_code"], {})[row["effective_date"]] = row["issued_shares"]
        if len(rows) < 1000:
            return result
        offset += len(rows)


def observation(volume, capital, source):
    if volume < 0 or capital <= 0:
        raise ValueError("Invalid volume or share capital")
    stored = int(capital) if int(capital) == capital else str(capital)
    return [volume, stored, format(Decimal(volume * 100) / capital, ".16f"), source]


def expansion(rows, n):
    window = rows[-2*n:]
    if len(window) != 2*n or not all(window):
        return None
    # Sum exact fractions. Even the saved 16-decimal daily percentages are
    # deliberately excluded from the calculation, including on repeat runs.
    rates = [Fraction(row[0]) / Fraction(row[1]) for row in window]
    prior, recent = sum(rates[:n]), sum(rates[n:])
    return float((recent - prior) * 100 / prior) if prior else None


def capital_for(code, day, latest, quote, filings):
    total = Decimal(quote[69])
    if day == latest:
        return total, "quote"
    # Macau Legend's temporary counter opened after a 10:1 consolidation.
    if code == "02994" and "2026-09-30" <= day < "2026-12-22" and total == 93017806:
        return 930178068, "pre-consolidation"
    if total == Decimal(quote[70] or 0) and filings:
        effective = max((d for d in filings if d <= day), default=None)
        if effective and filings[effective] > 0 and (filings[effective] == total or
                any(d > effective and shares == total for d, shares in filings.items())):
            return filings[effective], "filing"
    # Align pre-split trading volumes with capital in the same share units.
    if code == "01440" and day < "2026-11-23" <= latest:
        return total / 4, "estimated"
    if code == "02723" and day < "2026-10-16" <= latest:
        return total / 10, "estimated"
    # Bootstrap only. Keep the first estimate stable until a filing confirms it.
    return total, "estimated"


def universe():
    groups = json.loads((DATA / "market-insights.json").read_text())["constituents"]["indexes"]
    result = {}
    for group in groups.values():
        for member in group["members"]:
            code = str(member["code"]).zfill(5)
            # HSSI still lists Yunji under its retired split counter.
            result[code] = "02670" if code == "02915" and member["name"] in ("雲迹", "云迹") else code
    return result


def build(days, mapping, old, prices, reports, filings, fallback):
    latest = days[-1]
    history = {day: {} for day in days}
    summary = {"asOf": latest, "days": days, "byCode": {}}
    for code in sorted(set(mapping.values())):
        quote = prices.get(code)
        valid = valid_quote(quote, code, latest)
        extra = None
        for day in days:
            previous = old.get(day, {}).get(code)
            if previous and (previous[3] != "estimated" or not valid):
                history[day][code] = previous
                continue
            if not valid:
                continue
            capital, source = capital_for(code, day, latest, quote, filings.get(code))
            if previous:
                history[day][code] = previous if source == "estimated" else observation(previous[0], capital, source)
                continue
            key = "01680" if source == "pre-consolidation" else code
            volume = reports.get(day, {}).get(key)
            if volume is None and day == latest and quote[30][11:16] >= "11:59" and quote[6]:
                volume = int(Decimal(quote[6]))
            if volume is None:
                if extra is None:
                    extra = fallback(key)
                volume = extra.get(day)
            if volume is not None:
                history[day][code] = observation(volume, capital, source)
    for display, code in sorted(mapping.items()):
        rows = [history[d].get(code) for d in days]
        metrics = {}
        for n in WINDOWS:
            window = rows[-2*n:]
            metrics[f"d{n}"] = expansion(window, n)
            metrics[f"estimated{n}"] = any(row and row[3] == "estimated" for row in window)
            metrics[f"missing{n}"] = 2*n - len(window) + window.count(None)
        summary["byCode"][display] = metrics
    return history, summary


def daily_fallback(code):
    try:
        return {c[0]: int(Decimal(c[5])) for c in candles(code) if len(c) >= 6 and c[5] is not None}
    except (OSError, KeyError, TypeError, ValueError):
        print(f"::warning::Daily candles missing for {code}")
        return {}


def save(history, summary):
    for path, data in [(HISTORY, history), (SUMMARY, summary)]:
        path.write_text(json.dumps(data, separators=(",", ":"), sort_keys=True) + "\n")
    rows = summary["byCode"]
    print(summary["asOf"], len(rows), "codes", *(f"d{n}: {sum(r[f'd{n}'] is not None for r in rows.values())}" for n in WINDOWS))
    gaps = [c for c, row in rows.items() if row[f"missing{max(WINDOWS)}"]]
    if gaps:
        print("::warning::Incomplete turnover history: " + ",".join(gaps))
    if len(history[summary["asOf"]]) < len(set(universe().values())):
        raise RuntimeError("Incomplete latest trading day. Retry before open.")


def main():
    days = trading_days(datetime.now(HK))
    mapping = universe()
    codes = sorted(set(mapping.values()))
    old = json.loads(HISTORY.read_text()) if HISTORY.exists() else {}
    if old and max(old) > days[-1]:
        raise ValueError("Refusing to roll back turnover")
    needed = [d for d in days if not set(codes).issubset(old.get(d, {}))]
    prices, reports = {}, {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for batch in pool.map(quotes, [codes[i:i+50] for i in range(0, len(codes), 50)]):
            prices.update(batch)
        for day, report in zip(needed, pool.map(daily_report, needed)):
            reports[day] = report
    if sum(bool(valid_quote(prices.get(c), c, days[-1])) for c in codes) < .95 * len(codes):
        raise ValueError("Incomplete or stale share capital quotes")
    filings = {}
    if len(needed) > 1 or any(row[3] == "estimated" for d in days for row in old.get(d, {}).values()):
        try:
            filings = disclosure_history(days[0])
        except (OSError, ValueError):
            print("::warning::Unable to verify historical capital against filings, retaining estimates")
    history, summary = build(days, mapping, old, prices, reports, filings, daily_fallback)
    save(history, summary)


if __name__ == "__main__":
    main()
