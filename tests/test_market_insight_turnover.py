import json
import subprocess
import unittest
from decimal import Decimal
from pathlib import Path

from scripts import market_turnover as mt

ROOT = Path(__file__).resolve().parents[1]


class TurnoverTests(unittest.TestCase):
    def test_low_turnover_no_intermediate_rounding(self):
        rows = [mt.observation(n, 300000000000, "quote") for n in (2, 2, 2, 3, 3, 3)]
        self.assertEqual(rows[0][2], "0.0000000006666667")
        self.assertEqual(mt.expansion(rows, 3), 50)
        self.assertEqual(mt.expansion(rows * 2, 3), 50)
        self.assertAlmostEqual(mt.expansion(rows[::-1], 3), -100 / 3)
        self.assertIsNone(mt.expansion(rows[:-1], 3))
        self.assertIsNone(mt.expansion([None] + rows[1:], 3))
        self.assertEqual(mt.observation(1, Decimal("100.01"), "quote")[1], "100.01")

    def test_daily_capital_and_zero_base(self):
        a, b, z = [mt.observation(n, cap, "quote") for n, cap in ((1, 300), (1, 200), (0, 1))]
        self.assertEqual(mt.expansion([a]*10 + [b]*10, 10), 50)
        self.assertEqual(mt.expansion([a,b,z,b,z,a], 3), 0)
        self.assertEqual(mt.expansion([a]*3 + [z]*3, 3), -100)
        self.assertIsNone(mt.expansion([z]*3 + [a]*3, 3))

    def test_matched_capital_only(self):
        quote = [""] * 71
        quote[2], quote[30], quote[69], quote[70] = "00001", "2026/12/24 12:00:00", "1000", "500"
        self.assertFalse(mt.valid_quote(quote, "00001", "2026-12-28"))
        self.assertTrue(mt.valid_quote(quote, "00001", "2026-12-24"))
        filings = {"2026-11-30": 500, "2026-12-15": 1000}
        args = ("00001", "2026-12-02", "2026-12-24", quote, filings)
        self.assertEqual(mt.capital_for(*args), (1000, "estimated"))
        quote[70] = "1000"
        self.assertEqual(mt.capital_for(*args), (500, "filing"))
        self.assertEqual(mt.capital_for("00001", "2026-12-24", "2026-12-24", quote, filings), (1000, "quote"))

    def test_published_history_matches_windows(self):
        history = json.loads(mt.HISTORY.read_text())
        snapshot = json.loads(mt.SUMMARY.read_text())
        days = sorted(history)
        self.assertEqual(len(days), 60)
        self.assertEqual(snapshot["asOf"], days[-1])
        self.assertEqual(snapshot["days"], days)
        for code, row in snapshot["byCode"].items():
            if code == "02915" and code not in history[days[-1]]:
                code = "02670"
            rows = [history[d].get(code) for d in days]
            self.assertIsNotNone(rows[-1])
            for n in (3, 5, 10, 30):
                self.assertEqual(row["d" + str(n)], mt.expansion(rows, n))
                window = rows[-2*n:]
                self.assertEqual(row[f"missing{n}"], window.count(None))
                self.assertEqual(row[f"estimated{n}"], any(r and r[3] == "estimated" for r in window))

    def test_custom_turnover_filters(self):
        html = (ROOT / "index.html").read_text()
        block = html[html.index("const MARKET_INSIGHT_CUSTOM_METRICS"):html.index("const MARKET_OVERVIEW_METRIC_ORDER")]
        script = """
const assert = require("node:assert/strict");
const MARKET_INSIGHT_BASE_INDEXES = [{id:"large",code:"HSLI"}];
const state = {marketInsightCustomRequestId:0, marketInsightCustomActiveIds:["a"],
  marketInsightRows:["1","2","3"].map(rawCode=>({rawCode,primaryIndexId:"large"}))};
const render = () => {};
""" + block + """
const up={metric:"turnoverExpansion",span:"d5",value:"10",operator:"gt"};
const down={metric:"turnoverContraction",span:"d30",value:"20",operator:"lt"};
const bias={metric:"bias",span:"30",value:"0",operator:"gt"};
const conditions=[up,down];
state.marketInsightCustomFilters=[{id:"a",conditions}];
for(const cond of conditions){
  assert.equal(marketInsightCustomDefaultSpan(cond.metric),"d3");
  assert.deepEqual(marketInsightCustomSpanOptions(cond).map(o=>o[1]),["3日","5日","10日","30日"]);
  assert.ok(marketInsightCustomValidationError("test",[{...cond,value:"-1"}]));
  assert.ok(marketInsightCustomValidationError("test",[{...cond,span:"5w"}]));
  for(const span of ["d3","d5","d10","d30"]){
    const c={...cond,span};
    assert.equal(normalizeMarketInsightCustomCondition(c).span,span);
    const matches=x=>evaluateMarketInsightCustomConditions({turnover:{[span]:x}},[c]).matches;
    assert.equal(matches(cond===up?15:-15),true);
    for(const v of [null,undefined,0,cond===up?-15:15,cond===up?10:-20]) assert.equal(matches(v),false);
  }
}
const saved=normalizeMarketInsightCustomFilterRow({id:"a",name:"test",conditions});
assert.equal(marketInsightCustomFilterSummary(saved),"5日扩量 > 10% 且 30日缩量 < 20%");
assert.ok(evaluateMarketInsightCustomConditions({turnover:{d30:-20}},[{...down,operator:"eq"}]).matches);
let requests=0;
async function supabaseRequest(path,options){
  requests++;
  assert.deepEqual(JSON.parse(options.body).p_conditions,[bias]);
  return ["00001","00002","00003"].map(stock_code=>({stock_code,index_code:"HSLI",
    matches:stock_code==="00001",missing_condition_count:stock_code==="00003"?1:0}));
}
(async()=>{
  await loadMarketInsightCustomMetrics();
  assert.equal(requests,0);
  const snapshots=[{d5:11,d30:-18},{d5:50,d30:-10},{d5:null,d30:null}];
  const run=()=>{
    const {turnoverConditions,storedConditions}=activeMarketInsightConditions();
    const rows=state.marketInsightRows.map((r,i)=>({...r,turnover:snapshots[i]}));
    const result=filterMarketInsightCustomRows(rows,turnoverConditions,storedConditions.length>0);
    assert.equal(result.customMissingRows,1);
    return result.filteredRows.map(r=>r.rawCode);
  };
  assert.deepEqual(run(),["1","2"]);
  conditions.push(bias);
  await loadMarketInsightCustomMetrics();
  assert.equal(requests,1);
  assert.deepEqual(run(),["1"]);
  snapshots[0].d30=18;
  assert.deepEqual(run(),[]);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        subprocess.run(["node", "-e", script], check=True)

    def test_sort_filter_and_stars(self):
        html = (ROOT / "index.html").read_text()
        block = html[html.index("function marketInsightSortValue("):html.index("function marketInsightExcessCell(")]
        script = """
const assert = require("node:assert/strict");
const state = {marketInsightSort:{},marketTurnover:{asOf:"2026-12-24"}};
const escapeHtml = x => x;
""" + block + """
const rows = [[50,-10],[0,20],[-1,null],[null,0],[0.0001,1]].map(([d3,d10],order)=>({order,turnover:{d3,d10}}));
for(const [key,desc,asc] of [['d3',[0,4,1,2,3],[2,1,4,0,3]],['d10',[1,4,3,0,2],[0,3,4,1,2]]]){
  for(const [dir,want] of [['asc',asc],['desc',desc]]){
    state.marketInsightSort={key,dir};
    assert.deepEqual(sortedMarketInsightRows(rows).map(r=>r.order),want);
  }
}
assert.match(marketTurnoverCell(rows[0],3),/\\+50.00%/);
assert.match(marketTurnoverCell(rows[0],10),/-10.00%/);
assert.equal(marketInsightRating(rows[4]).score,0);
assert.deepEqual(MARKET_INSIGHT_RATING_RULES.slice(7).map(r=>r.label),["3日扩量","10日扩量","3日缩量","10日缩量"]);
const signals = row => marketInsightRating(row).rules.slice(7);
assert.deepEqual(rows.map(signals),[
  [true,false,false,true],
  [false,true,false,false],
  [false,false,true,false],
  [false,false,false,false],
  [true,true,false,false]
]);
const shrinking = {turnover:{d3:-0.0001,d10:-100}};
assert.deepEqual(signals(shrinking),[false,false,true,true]);
assert.equal(marketInsightRating(shrinking).score,0);
assert.deepEqual(signals({}),[false,false,false,false]);
"""
        subprocess.run(["node", "-e", script], check=True)
