import { verifiedShortRatio, shortChange } from "./short-position-ratios.mjs";
import fs from "node:fs/promises";
import { refreshMarketInsightNames } from "./market-insight-names.mjs";

const DATA_FILE = new URL("../data/market-insights.json", import.meta.url);
const SUPABASE_URL = String(process.env.SUPABASE_URL || "").replace(/\/$/, "");
const SUPABASE_KEY = String(process.env.SUPABASE_SERVICE_ROLE_KEY || "");
const PAGE_SIZE = 1000;
const DAY_MS = 86400000;
const CURRENT_UNIVERSE_FIELDS = [
  "index_code", "stock_code", "week_date", "index_return_quality", "close_price",
  "bias_5w_pct", "bias_30w_pct", "bias_40w_pct", "bias_50w_pct",
  "bias_speed_5w_pct", "bias_speed_30w_pct", "bias_speed_40w_pct", "bias_speed_50w_pct",
  "percentile_5w_2y", "percentile_30w_2y", "percentile_40w_2y", "percentile_50w_2y",
  "five_week_return_pct", "index_five_week_return_pct", "excess_five_week_return_pct",
  "short_ratio_pct", "short_change_5w_pct", "connect_holding_ratio_pct", "connect_change_5w_pct"
];
const CURRENT_WEEKLY_FIELDS = CURRENT_UNIVERSE_FIELDS.filter((field) => ![
  "short_ratio_pct", "short_change_5w_pct", "connect_holding_ratio_pct", "connect_change_5w_pct"
].includes(field));

if (!SUPABASE_URL || !SUPABASE_KEY) throw new Error("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required");

const snapshot = JSON.parse(await fs.readFile(DATA_FILE, "utf8"));
const indexCodeById = { hstech:"HSTECH", hsli:"HSLI", hsmi:"HSMI", hssi:"HSSI", stockconnect:"STOCK_CONNECT" };

const startedAt = Date.now();
function isoDate(daysAgo) {
  return new Date(startedAt - daysAgo * DAY_MS).toISOString().slice(0, 10);
}

async function fetchRows(table, query) {
  const rows = [];
  for (let offset = 0; ; offset += PAGE_SIZE) {
    let page;
    for (let attempt = 1; ; attempt++) {
      try {
        const response = await fetch(`${SUPABASE_URL}/rest/v1/${table}?${query}`, {
          signal:AbortSignal.timeout(45000),
          headers: {
            apikey:SUPABASE_KEY,
            authorization:`Bearer ${SUPABASE_KEY}`,
            range:`${offset}-${offset + PAGE_SIZE - 1}`,
            "range-unit":"items"
          }
        });
        if (!response.ok) throw new Error(`${table}: ${response.status} ${await response.text()}`);
        page = await response.json();
        break;
      } catch (error) {
        if (attempt >= 4) throw error;
        console.warn(`Retrying ${table} at offset ${offset} (attempt ${attempt})`);
        await new Promise((resolve) => setTimeout(resolve, 1000 * 2 ** attempt));
      }
    }
    rows.push(...page);
    if (page.length < PAGE_SIZE) break;
  }
  return rows;
}

function number(value) {
  if (value == null || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function groupBy(rows, key) {
  const result = new Map();
  rows.forEach((row) => {
    const value = row[key];
    if (!result.has(value)) result.set(value, []);
    result.get(value).push(row);
  });
  return result;
}

function percentile(values, current) {
  const usable = values.filter(Number.isFinite).sort((a, b) => a - b);
  if (!usable.length || !Number.isFinite(current)) return null;
  const lower = usable.filter((value) => value < current).length;
  const equal = usable.filter((value) => value === current).length;
  return usable.length === 1 ? 100 : (lower + .5 * Math.max(0, equal - 1)) / (usable.length - 1) * 100;
}

// Bound offsets and follow the database indexes. A day's rows can span pages.
async function fetchHistory(table, query, dateField, days) {
  const rows = [];
  for (let from = days; from >= 0; from -= 28) {
    const page = await fetchRows(table,
      `${query}&${dateField}=gte.${isoDate(from)}&${dateField}=lt.${isoDate(from - 28)}&order=${dateField}.desc,stock_code.asc`);
    rows.push(...page.reverse());
  }
  return rows;
}

async function fetchWeeklyRows(fields, days) {
  const rows = [];
  for (const indexCode of Object.values(indexCodeById)) {
    rows.push(...await fetchHistory("hk_market_insight_metrics_weekly",
      `select=${fields}&index_code=eq.${indexCode}`, "week_date", days));
  }
  return rows;
}

function finishMetric(label, description, trend, currentCodes, eligibleCodes, asOf) {
  const current = trend.at(-1)?.value ?? null;
  const previous = trend.at(-2)?.value ?? null;
  return {
    label, description, asOf,
    numerator:currentCodes.length,
    denominator:eligibleCodes.length,
    value:current,
    change:Number.isFinite(current) && Number.isFinite(previous) ? current - previous : null,
    percentile:percentile(trend.map((point) => point.value), current),
    matchingCodes:currentCodes,
    eligibleCodes,
    trend:trend.slice(-52)
  };
}

function metricTrend(dates, codes, signalAt) {
  return dates.map((date) => {
    const matching = [], eligible = [];
    codes.forEach((code) => {
      const signal = signalAt(code, date);
      if (signal === null) return;
      eligible.push(code);
      if (signal) matching.push(code);
    });
    return { date, value:eligible.length ? matching.length / eligible.length * 100 : null, numerator:matching.length, denominator:eligible.length };
  }).filter((point) => point.denominator);
}

const [weeklyRows, currentWeeklyRows, shortRows, connectRows, securities] = await Promise.all([
  fetchWeeklyRows("index_code,stock_code,week_date,bias_5w_pct,bias_speed_30w_pct", 760),
  fetchWeeklyRows(CURRENT_WEEKLY_FIELDS.join(","), 45),
  fetchHistory("hk_short_positions_weekly", "select=stock_code,report_date,short_ratio_pct,ratio_quality,short_shares,issued_shares", "report_date", 420),
  fetchHistory("hk_stock_connect_holdings_daily", "select=stock_code,holding_date,total_holding_shares,holding_ratio_pct,source_reported_ratio_pct,ratio_quality&total_holding_shares=not.is.null&completeness=eq.official_aggregate", "holding_date", 420),
  fetchRows("market_securities", "select=stock_code,name_zh,name_en&order=stock_code.asc")
]);

const latestConnectDate = connectRows.at(-1)?.holding_date;
const latestConnectRows = connectRows.filter((row) => row.holding_date === latestConnectDate && number(row.total_holding_shares) > 0);
if (!latestConnectDate || latestConnectRows.length < 100) throw new Error("Latest official Stock Connect universe is incomplete");
const securityByCode = new Map(securities.map((row) => [row.stock_code, row]));
const displayCode = (code) => String(code).padStart(5, "0").replace(/^0/, "");
snapshot.constituents ||= { indexes:{} };
snapshot.constituents.indexes ||= {};
snapshot.constituents.indexes.stockconnect = {
  label:"港股通",
  code:"STOCK_CONNECT",
  quoteId:"",
  asOf:latestConnectDate,
  sourceUrl:"https://www3.hkexnews.hk/sdw/search/mutualmarket.aspx?t=hk",
  members:latestConnectRows.map((row) => {
    const security = securityByCode.get(row.stock_code) || {};
    return { code:displayCode(row.stock_code), name:security.name_zh || security.name_en || row.stock_code };
  }).sort((a, b) => a.code.localeCompare(b.code))
};
// Use one comparison date across the universe. A holiday can move a report
// within the comparison week, but a long gap is not a valid comparison.
function comparisonRows(rows, dateField, asOf, weeks = 5) {
  const cutoff = new Date(asOf).getTime() - weeks * 7 * DAY_MS;
  const target = new Date(cutoff).toISOString().slice(0, 10);
  const day = rows.findLast(row => row[dateField] <= target)?.[dateField];
  if (!day || cutoff - new Date(day).getTime() >= 7 * DAY_MS) return new Map();
  return new Map(rows.filter(row => row[dateField] === day).map(row => [row.stock_code, row]));
}

function connectPosition(row, previous) {
  // Compare percentages on the same basis at both endpoints. Never infer a
  // historical ratio from today's share count, or carry a missing stock forward.
  const published = number(row.source_reported_ratio_pct);
  const calculated = item => item?.ratio_quality === "missing_denominator" ? null : number(item?.holding_ratio_pct);
  const ratio = published ?? calculated(row);
  const prior = published !== null ? number(previous?.source_reported_ratio_pct) : calculated(previous);
  return {
    shares:number(row.total_holding_shares), ratio,
    basis:published !== null ? "hkex" : ratio !== null ? "calculated" : null,
    change5w:ratio !== null && prior !== null ? Number((ratio - prior).toFixed(8)) : null
  };
}

const connectPrevious = comparisonRows(connectRows, "holding_date", latestConnectDate);
const publishedCount = latestConnectRows.filter(row => number(row.source_reported_ratio_pct) !== null).length;
if (latestConnectDate < isoDate(8) || latestConnectDate < snapshot.stockConnect?.asOf || publishedCount < latestConnectRows.length * .8 ||
    latestConnectRows.length < Object.keys(snapshot.stockConnect?.byCode || {}).length * .8) {
  throw new Error(`Incomplete HKEX positions for ${latestConnectDate}: ${publishedCount} disclosed ratios`);
}
const recentCoverage = [...groupBy(connectRows.filter(row => row.holding_date >= isoDate(121)), "holding_date")]
  .map(([date, rows]) => ({
    date, holdings:rows.length,
    published:rows.filter(row => number(row.source_reported_ratio_pct) !== null).length,
    calculated:rows.filter(row => number(row.holding_ratio_pct) !== null).length
  }));
snapshot.stockConnect = {
  asOf:latestConnectDate, ratiosIncluded:true, recentCoverage,
  sourceUrl:"https://www3.hkexnews.hk/sdw/search/mutualmarket.aspx?t=hk",
  byCode:Object.fromEntries(latestConnectRows.map(row => [
    displayCode(row.stock_code), connectPosition(row, connectPrevious.get(row.stock_code))
  ]))
};

const latestWeeklyByIndexAndCode = new Map();
currentWeeklyRows.forEach((row) => latestWeeklyByIndexAndCode.set(`${row.index_code}:${row.stock_code}`, row));
// Read the report and its denominator together. Do not carry older positions
// into a newer disclosure when a stock is absent or lacks a denominator.
const shortDate = shortRows.at(-1)?.report_date;
if (!shortDate || shortDate < snapshot.shortPositions.asOf ||
    (process.env.SFC_EXPECTED_DATE && shortDate !== process.env.SFC_EXPECTED_DATE)) {
  throw new Error(`SFC ratios not ready for ${process.env.SFC_EXPECTED_DATE || snapshot.shortPositions.asOf}`);
}
const shortReport = await fetchRows("hk_short_positions_weekly",
  `select=stock_code,report_date,short_shares,short_value_hkd,issued_shares,ratio_quality,short_ratio_pct,source_url&report_date=eq.${shortDate}&order=stock_code.asc`);
const tracked = new Set(Object.values(snapshot.constituents.indexes).flatMap(index =>
  index.members.map(member => String(member.code).padStart(5, "0"))));
const trackedReport = shortReport.filter(row => tracked.has(row.stock_code));
const shortLatestByCode = new Map(shortRows.filter(row => row.report_date === shortDate).map(row => [row.stock_code, row]));
const shortPrevious = comparisonRows(shortRows, "report_date", shortDate);
const comparisonDate = shortPrevious.values().next().value?.report_date ?? null;
const shortPrevious10w = comparisonRows(shortRows, "report_date", shortDate, 10);
const comparisonDate10w = shortPrevious10w.values().next().value?.report_date ?? null;
const capitalStart = new Date(Date.parse(comparisonDate10w || comparisonDate || shortDate) - 62 * DAY_MS).toISOString().slice(0,10);
const classHistory = groupBy(await fetchRows("hk_issued_shares_official",
  `select=stock_code,effective_date,source_priority,issued_shares_ex_treasury,share_class,parser_version&effective_date=gte.${capitalStart}&effective_date=lte.${shortDate}&order=stock_code.asc,effective_date.asc,source_priority.asc,share_class.asc`), "stock_code");
const byCode = {};
let validRatios = 0;
for (const row of trackedReport) {
  const latest = shortLatestByCode.get(row.stock_code);
  const previous = shortPrevious.get(row.stock_code);
  const history = classHistory.get(row.stock_code) || [];
  const ratio = verifiedShortRatio(row, history);
  const shares = number(row.short_shares);
  const issued = number(row.issued_shares);
  if (ratio !== null) {
    if (!(issued > 0) || shares === null || Math.abs(shares / issued * 100 - ratio) > 1e-7 ||
        latest?.report_date !== shortDate || number(latest.short_ratio_pct) !== ratio) {
      throw new Error(`Inconsistent SFC ratio for ${row.stock_code} on ${shortDate}`);
    }
    validRatios++;
  }
  const prior = verifiedShortRatio(previous, history);
  const security = securityByCode.get(row.stock_code);
  byCode[displayCode(row.stock_code)] = {
    shares, valueHkd:number(row.short_value_hkd), name:security?.name_en || security?.name_zh || row.stock_code,
    issuedShares:ratio === null ? null : issued, quality:ratio === null ? "missing_denominator" : row.ratio_quality, ratio,
    previousShares:prior === null ? null : previous.short_shares,
    previousIssuedShares:prior === null ? null : previous.issued_shares,
    change10w:shortChange(ratio, verifiedShortRatio(shortPrevious10w.get(row.stock_code), history)),
    change5w:shortChange(ratio, prior)
  };
}
if (trackedReport.length < 100 || validRatios < trackedReport.length * .8) {
  throw new Error(`Incomplete SFC ratios: ${validRatios}/${trackedReport.length} on ${shortDate}`);
}
snapshot.shortPositions = { asOf:shortDate, comparisonDate, comparisonDate10w, ratiosIncluded:true, sourceUrl:snapshot.shortPositions.sourceUrl,
  reportUrl:shortReport[0].source_url, byCode };
console.log(`SFC ${shortDate}: ${validRatios}/${trackedReport.length} ratios, ${shortReport.length} reports`);
const currentUniverseRows = [...latestWeeklyByIndexAndCode.values()].map((row) => {
  const short = byCode[displayCode(row.stock_code)];
  const connect = snapshot.stockConnect.byCode[displayCode(row.stock_code)];
  return {
    ...row,
    short_ratio_pct:short?.ratio ?? null,
    short_change_5w_pct:short?.change5w ?? null,
    connect_holding_ratio_pct:connect?.ratio ?? null,
    connect_change_5w_pct:connect?.change5w ?? null
  };
});
const asOf = currentUniverseRows.map((row) => row.week_date).filter(Boolean).sort().at(-1);
if (!asOf || asOf < isoDate(9) || asOf < snapshot.currentUniverse?.asOf) {
  throw new Error(`Missing or stale weekly metrics: ${asOf}. Keeping the previous snapshot.`);
}
for (const { code, members } of Object.values(snapshot.constituents.indexes)) {
  const eligible = new Set(members.map((member) => String(member.code).padStart(5, "0")));
  const valid = currentUniverseRows.filter((row) => row.index_code === code && eligible.has(row.stock_code)
    && row.week_date === asOf && row.index_return_quality === "official_hsi"
    && row.bias_5w_pct != null && row.excess_five_week_return_pct != null);
  if (valid.length < eligible.size * .8) {
    throw new Error(`Incomplete weekly metrics: ${code} ${asOf} ${valid.length}/${eligible.size}`);
  }
  console.log(`${code} ${asOf}: ${valid.length}/${eligible.size} with weekly bias and excess return`);
}
snapshot.currentUniverse = {
  asOf,
  fields:CURRENT_UNIVERSE_FIELDS,
  rows:currentUniverseRows.map((row) => CURRENT_UNIVERSE_FIELDS.map((field) => row[field] ?? null))
};

const scopeMembers = Object.fromEntries(Object.entries(snapshot.constituents.indexes).map(([id, item]) => [id, new Set((item.members || []).map((member) => String(member.code).padStart(5, "0")))]));
scopeMembers.all = new Set(Object.values(scopeMembers).flatMap((codes) => [...codes]));

const weeklyByIndexCode = new Map();
weeklyRows.forEach((row) => {
  const key = `${row.index_code}:${row.stock_code}`;
  if (!weeklyByIndexCode.has(key)) weeklyByIndexCode.set(key, new Map());
  weeklyByIndexCode.get(key).set(row.week_date, row);
});
const weeklyDates = [...new Set(weeklyRows.map((row) => row.week_date))].sort();
const shortDates = [...new Set(shortRows.map((row) => row.report_date))].sort();
const connectDates = [...new Set(connectRows.map((row) => row.holding_date))].sort();
const shortByCode = new Map([...groupBy(shortRows, "stock_code")].map(([code, rows]) => [code, new Map(rows.map((row) => [row.report_date, row.ratio_quality === "official" ? number(row.short_ratio_pct) : null]))]));
const connectByCode = new Map([...groupBy(connectRows, "stock_code")].map(([code, rows]) => [code, new Map(rows.map((row) => [row.holding_date, number(row.total_holding_shares)]))]));

function weekRowsForScope(scopeId, date) {
  const members = scopeMembers[scopeId] || new Set();
  const result = new Map();
  const indexIds = scopeId === "all" ? Object.keys(indexCodeById) : [scopeId];
  indexIds.forEach((id) => members.forEach((code) => {
    if (result.has(code)) return;
    const row = weeklyByIndexCode.get(`${indexCodeById[id]}:${code}`)?.get(date);
    if (row) result.set(code, row);
  }));
  return result;
}

function consecutiveSignal(series, dates, date, intervals, direction = "up") {
  const index = dates.indexOf(date);
  if (index < intervals) return null;
  const window = dates.slice(index - intervals, index + 1).map((day) => series?.get(day));
  if (window.some((value) => !Number.isFinite(value))) return null;
  return window.slice(1).every((value, offset) => direction === "up" ? value > window[offset] : value < window[offset]);
}

function weeklyLastDates(dates) {
  const byWeek = new Map();
  dates.forEach((date) => {
    const value = new Date(`${date}T00:00:00Z`);
    const monday = new Date(value.getTime() - ((value.getUTCDay() + 6) % 7) * DAY_MS).toISOString().slice(0, 10);
    byWeek.set(monday, date);
  });
  return [...byWeek.values()].sort();
}

const scopes = {};
for (const scopeId of ["all", "stockconnect", "hstech", "hsli", "hsmi", "hssi"]) {
  const codes = [...scopeMembers[scopeId]];
  // 行情源偶尔会为单只股票写入非标准周日期。只有覆盖当前范围至少六成股票的
  // 日期才可作为市场截面，避免 1/500 之类的残缺周污染广度、连续性和环比。
  const minimumWeeklyCoverage = Math.max(1, Math.ceil(codes.length * .6));
  const scopeWeeklyDates = weeklyDates.filter((date) => weekRowsForScope(scopeId, date).size >= minimumWeeklyCoverage).slice(-104);
  const breadthTrend = scopeWeeklyDates.map((date) => {
    const rows = weekRowsForScope(scopeId, date);
    const eligible = [...rows].filter(([, row]) => number(row.bias_5w_pct) !== null);
    const matching = eligible.filter(([, row]) => number(row.bias_5w_pct) > 0);
    return { date, value:eligible.length ? matching.length / eligible.length * 100 : null, numerator:matching.length, denominator:eligible.length };
  }).filter((point) => point.denominator);
  const momentumTrend = scopeWeeklyDates.map((date, dateIndex) => {
    const matching = [], eligible = [];
    if (dateIndex < 2) return { date, value:null, numerator:0, denominator:0 };
    const dates = scopeWeeklyDates.slice(dateIndex - 2, dateIndex + 1);
    codes.forEach((code) => {
      const values = dates.map((day) => {
        const indexes = scopeId === "all" ? Object.keys(indexCodeById) : [scopeId];
        for (const id of indexes) {
          const value = number(weeklyByIndexCode.get(`${indexCodeById[id]}:${code}`)?.get(day)?.bias_speed_30w_pct);
          if (value !== null) return value;
        }
        return null;
      });
      if (values.some((value) => value === null)) return;
      eligible.push(code);
      if (values.every((value) => value > 0)) matching.push(code);
    });
    return { date, value:eligible.length ? matching.length / eligible.length * 100 : null, numerator:matching.length, denominator:eligible.length };
  }).filter((point) => point.denominator);
  const shortTrend = metricTrend(shortDates.slice(-104), codes, (code, date) => consecutiveSignal(shortByCode.get(code), shortDates, date, 3));
  const connectTrend = metricTrend(weeklyLastDates(connectDates).slice(-104), codes, (code, date) => consecutiveSignal(connectByCode.get(code), connectDates, date, 5));
  const latestWeek = breadthTrend.at(-1)?.date;
  const latestWeekRows = latestWeek ? weekRowsForScope(scopeId, latestWeek) : new Map();
  const breadthEligible = [...latestWeekRows].filter(([, row]) => number(row.bias_5w_pct) !== null).map(([code]) => code);
  const breadthMatching = [...latestWeekRows].filter(([, row]) => number(row.bias_5w_pct) > 0).map(([code]) => code);
  const latestMomentum = momentumTrend.at(-1);
  const latestShort = shortTrend.at(-1);
  const latestConnect = connectTrend.at(-1);
  const signalCodes = (date, dates, series, intervals) => codes.filter((code) => consecutiveSignal(series.get(code), dates, date, intervals) === true);
  const eligibleSignalCodes = (date, dates, series, intervals) => codes.filter((code) => consecutiveSignal(series.get(code), dates, date, intervals) !== null);
  const latestMomentumDate = latestMomentum?.date;
  const momentumDates = latestMomentumDate ? scopeWeeklyDates.slice(scopeWeeklyDates.indexOf(latestMomentumDate) - 2, scopeWeeklyDates.indexOf(latestMomentumDate) + 1) : [];
  const momentumValues = (code) => momentumDates.map((day) => {
    for (const id of (scopeId === "all" ? Object.keys(indexCodeById) : [scopeId])) {
      const value = number(weeklyByIndexCode.get(`${indexCodeById[id]}:${code}`)?.get(day)?.bias_speed_30w_pct);
      if (value !== null) return value;
    }
    return null;
  });
  const momentumEligible = codes.filter((code) => momentumValues(code).every((value) => value !== null));
  const momentumMatching = momentumEligible.filter((code) => momentumValues(code).every((value) => value > 0));
  scopes[scopeId] = { metrics:{
    breadth:finishMetric("短期多头广度", "5周乖离率 > 0", breadthTrend, breadthMatching, breadthEligible, latestWeek),
    momentum:finishMetric("中期趋势持续改善", "30周乖离率速度连续3周 > 0", momentumTrend, momentumMatching, momentumEligible, latestMomentumDate),
    short:finishMetric("空头压力扩散", "空头持仓比例连续3个SFC报告期上升", shortTrend, latestShort ? signalCodes(latestShort.date, shortDates, shortByCode, 3) : [], latestShort ? eligibleSignalCodes(latestShort.date, shortDates, shortByCode, 3) : [], latestShort?.date),
    connect:finishMetric("南向持续增持", "港股通持股数连续5个交易日增加", connectTrend, latestConnect ? signalCodes(latestConnect.date, connectDates, connectByCode, 5) : [], latestConnect ? eligibleSignalCodes(latestConnect.date, connectDates, connectByCode, 5) : [], latestConnect?.date)
  }};
}

if (scopes.all.metrics.short.asOf !== shortDate) {
  throw new Error(`SFC trend does not cover ${shortDate}`);
}
// A re-used HK ticker can retain the delisted issuer's name in the security master.
if (/ZHONGJI INNOLIGHT/i.test(byCode["3308"]?.name || "")) {
  for (const {members} of Object.values(snapshot.constituents.indexes)) {
    for (const member of members) {
      if (Number(member.code) === 3308 && member.name === "金鹰商贸集团") member.name = "中际旭创";
    }
  }
}
await refreshMarketInsightNames(snapshot);
snapshot.marketOverview = { generatedAt:new Date().toISOString(), scopes };
snapshot.generatedAt = new Date().toISOString();
await fs.writeFile(DATA_FILE, `${JSON.stringify(snapshot, null, 2)}\n`);
console.log(`Updated market overview from ${weeklyRows.length} weekly, ${shortRows.length} short and ${connectRows.length} connect rows.`);
