from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).parents[1]


class MarketInsightNameTests(unittest.TestCase):
    def test_chinese_names_quote_matching_and_fallback(self):
        subprocess.run(["node", "--input-type=module", "-e", """
import assert from 'node:assert/strict';
import { refreshMarketInsightNames } from './scripts/market-insight-names.mjs';
const members = [
  {code:"0470",name:"WUXI LEAD INTELLIGENT EQUIPMENT CO., LTD."},
  {code:"2050",name:"ZHEJIANG SANHUA INTELLIGENT CONTROLS CO., LTD."},
  {code:"2629",name:"MIRXES HOLDING COMPANY LIMITED"}
];
const snapshot={constituents:{indexes:{
  stockconnect:{members}, hssi:{members:[{code:"2050",name:"三花智控"}]}
}}};
await refreshMarketInsightNames(snapshot, async codes=>{
  assert.deepEqual(codes,["0470","2629"]);
  return {"00470":"先导智能","02629":"MIRXES-B"};
});
assert.deepEqual(snapshot.stockNames,{"0470":"先导智能","2050":"三花智控"});
await refreshMarketInsightNames(snapshot, async ()=>({}));
assert.equal(snapshot.stockNames["0470"],"先导智能");
assert.equal(members[0].name,"WUXI LEAD INTELLIGENT EQUIPMENT CO., LTD.");
"""], cwd=ROOT, check=True)

    def test_names_in_merged_list_watchlist_and_search(self):
        html = (ROOT / "index.html").read_text()
        source = html[html.index("function marketInsightConstituents("):html.index("function marketInsightIndexMeta(")]
        subprocess.run(["node", "-e", source + """
const assert=require("node:assert/strict"), stockCatalog=[];
const MARKET_INSIGHT_BASE_INDEXES=[{id:"stockconnect"},{id:"hssi"}];
const original="WUXI LEAD INTELLIGENT EQUIPMENT CO., LTD.";
const state={marketInsightWatchlistCodes:["0470"],marketInsightSnapshot:{
  stockNames:{"0470":"先导智能","2050":"三花智控"},
  constituents:{indexes:{stockconnect:{members:[{code:"0470",name:original},{code:"2050",name:"ZHEJIANG SANHUA"}]},
    hssi:{members:[{code:"2050",name:"三花智控"}]}}}
}};
const rows=marketInsightConstituents("all");
assert.deepEqual(rows.map(r=>r.name),["先导智能","三花智控"]);
assert.equal(marketInsightConstituents("watchlist")[0].name,"先导智能");
assert.ok(marketInsightNameTitle(rows[0]).includes(original));
for(const query of ["先导智能","wuxi lead","0470"])assert.equal(marketInsightGlobalSearch(query)[0].rawCode,"0470");
"""], cwd=ROOT, check=True)
