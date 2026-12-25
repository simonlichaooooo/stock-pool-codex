// Keep source names intact for tooltips and English searches. Only request
// names missing from every index, never one network request per table row.
const hasChinese = name => /\p{Script=Han}/u.test(name || "");

async function quoteNames(codes) {
  const query = codes.map(code => "hk" + code.padStart(5, "0")).join(",");
  const response = await fetch("https://qt.gtimg.cn/q=" + query, { signal:AbortSignal.timeout(10000) });
  if (!response.ok) throw new Error("HTTP " + response.status);
  const text = new TextDecoder("gb18030").decode(await response.arrayBuffer());
  const names = {};
  for (const [, symbol, fields] of text.matchAll(/v_hk(\d{5})="([^"]+)"/g)) {
    const [, name, code] = fields.split("~");
    if (symbol === code && name && !name.includes("�")) names[code] = name.trim();
  }
  return names;
}

export async function refreshMarketInsightNames(snapshot, lookup = quoteNames) {
  const known = new Map(), needed = new Set();
  for (const group of Object.values(snapshot.constituents.indexes)) {
    for (const member of group.members) {
      const code = String(member.code).padStart(4, "0");
      if (hasChinese(member.name)) known.set(code, member.name);
      else if (/^\d{4,5}$/.test(code)) needed.add(code);
    }
  }
  const missing = [...needed].filter(code => !known.has(code));
  for (let start = 0; start < missing.length; start += 60) {
    const batch = missing.slice(start, start + 60);
    try {
      const names = await lookup(batch);
      for (const code of batch) {
        const name = names[code.padStart(5, "0")];
        if (hasChinese(name)) known.set(code, name);
      }
    } catch (error) {
      console.warn("Unable to refresh HK stock names, keeping saved names:", error.message);
    }
  }
  const stockNames = {};
  for (const code of [...needed].sort()) {
    const name = known.get(code) || snapshot.stockNames?.[code];
    if (hasChinese(name)) stockNames[code] = name;
  }
  snapshot.stockNames = stockNames;
}
