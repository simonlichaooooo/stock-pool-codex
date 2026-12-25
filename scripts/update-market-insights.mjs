import fs from "node:fs/promises";
import { refreshMarketInsightNames } from "./market-insight-names.mjs";

const DATA_FILE = new URL("../data/market-insights.json", import.meta.url);
const HSI_CONSTITUENT_SOURCES = [
  { id: "hstech", label: "恒生科技", code: "HSTECH", quoteId: "124.HSTECH", url: "https://www.hsi.com.hk/data/chi/rt/index-series/hstech/constituents.do", officialName: "恒生科技指數" },
  { id: "hsli", label: "大型股", code: "HSLI", quoteId: "124.HSLI", url: "https://www.hsi.com.hk/data/chi/rt/index-series/sizeindexes/constituents.do", officialName: "恒生綜合大型股指數" },
  { id: "hsmi", label: "中型股", code: "HSMI", quoteId: "124.HSMI", url: "https://www.hsi.com.hk/data/chi/rt/index-series/sizeindexes/constituents.do", officialName: "恒生綜合中型股指數" },
  { id: "hssi", label: "小型股", code: "HSSI", quoteId: "124.HSSI", url: "https://www.hsi.com.hk/data/chi/rt/index-series/sizeindexes/constituents.do", officialName: "恒生綜合小型股指數" }
];

const current = JSON.parse(await fs.readFile(DATA_FILE, "utf8"));

async function fetchText(url) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 30000);
  try {
    const response = await fetch(url, {
      signal: controller.signal,
      headers: {
        "user-agent": "Mozilla/5.0 (compatible; stock-pool-market-insights/1.0)",
        "accept-language": "en-US,en;q=0.9,zh-HK;q=0.8"
      }
    });
    if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
    return await response.text();
  } finally {
    clearTimeout(timer);
  }
}

async function updateConstituents(next) {
  const previousIndexes = current.constituents?.indexes || {};
  const payloads = new Map();
  for (const source of HSI_CONSTITUENT_SOURCES) {
    if (!payloads.has(source.url)) payloads.set(source.url, JSON.parse(await fetchText(source.url)));
  }
  const indexes = {};
  for (const source of HSI_CONSTITUENT_SOURCES) {
    const payload = payloads.get(source.url);
    const series = payload?.indexSeriesList?.[0];
    const index = series?.indexList?.find((item) => item.indexName === source.officialName);
    if (!index?.constituentContent?.length) throw new Error(`HSI did not return constituents for ${source.code}`);
    const previousIndex = previousIndexes[source.id] || {};
    const previousMembers = new Map((previousIndex.members || []).map((item) => [String(item.code || "").padStart(4, "0"), item]));
    indexes[source.id] = {
      label: source.label,
      code: source.code,
      quoteId: source.quoteId,
      asOf: String(series.constituentsDate || payload.requestDate || "").slice(0, 10),
      sourceUrl: source.url,
      ...(previousIndex.weightAsOf ? { weightAsOf:previousIndex.weightAsOf } : {}),
      ...(previousIndex.weightEffectiveDate ? { weightEffectiveDate:previousIndex.weightEffectiveDate } : {}),
      members: index.constituentContent.map((item) => {
        const code = String(item.code || "").padStart(4, "0");
        const previous = previousMembers.get(code);
        return {
          code,
          name:previous?.name || item.constituentName,
          ...(Number.isFinite(Number(previous?.weight)) ? { weight:Number(previous.weight) } : {})
        };
      }).filter((item) => item.code && item.name)
    };
  }
  // 港股通范围由每日官方持仓任务维护；刷新恒生成分时保留该独立范围。
  if (previousIndexes.stockconnect?.members?.length) indexes.stockconnect = previousIndexes.stockconnect;
  next.constituents = { indexes };
}

// SFC reports and ratios are published together by update-market-overview.
const next = structuredClone(current);
await updateConstituents(next);

await refreshMarketInsightNames(next);
const comparableCurrent = { ...current, generatedAt: undefined };
const comparableNext = { ...next, generatedAt: undefined };
if (JSON.stringify(comparableCurrent) === JSON.stringify(comparableNext)) {
  console.log("Market insight snapshot is already current.");
  process.exit(0);
}
next.generatedAt = new Date().toISOString();
await fs.writeFile(DATA_FILE, `${JSON.stringify(next, null, 2)}\n`);
console.log("Updated market insight constituents.");
