import pathlib
import unittest
import subprocess


HTML = (pathlib.Path(__file__).parents[1] / "index.html").read_text(encoding="utf-8")


class MarketInsightConnectMissingRatioTests(unittest.TestCase):
    def test_official_disclosures_and_calculations_use_matching_baselines(self):
        source = (pathlib.Path(__file__).parents[1] / "scripts/update-market-overview.mjs").read_text()
        code = source[source.index("function number("):source.index("function groupBy(")]
        code += source[source.index("function comparisonRows("):source.index("const connectPrevious =")]
        code += HTML[HTML.index("function marketInsightStoredConnectRatio("):HTML.index("function marketInsightTrendAnalysis(")]
        subprocess.run(["node", "-e", code + """
const assert = require("node:assert/strict"), DAY_MS=86400000;
const previous = {stock_code:"00700",holding_date:"2026-11-19",source_reported_ratio_pct:12.01,holding_ratio_pct:11};
const latest = {stock_code:"00700",holding_date:"2026-12-24",total_holding_shares:1118467479,
  completeness:"official_aggregate",source_reported_ratio_pct:12.3,holding_ratio_pct:12.30079};
const dates=comparisonRows([{stock_code:"00001",holding_date:"2026-09-25"},previous,latest],"holding_date",latest.holding_date);
assert.equal(dates.size,1);
assert.deepEqual(connectPosition(latest,dates.get("00700")),{shares:1118467479,ratio:12.3,basis:"hkex",change5w:0.29});
assert.equal(marketInsightStoredConnectRatio(latest),12.3);
assert.equal(connectPosition(latest,{}).change5w,null);
assert.equal(connectPosition({...latest,source_reported_ratio_pct:0},previous).ratio,0);
const derived={...latest,source_reported_ratio_pct:null};
assert.equal(connectPosition(derived,previous).change5w,1.30079);
assert.equal(marketInsightStoredConnectRatio(derived),12.30079);
const absent={...derived,ratio_quality:"missing_denominator"};
assert.equal(connectPosition(absent,previous).ratio,null);
assert.equal(marketInsightStoredConnectRatio(absent),null);
"""], check=True)

    def test_missing_ratio_is_not_recomputed_with_a_fallback_denominator(self):
        helper = HTML.split("function marketInsightStoredConnectRatio", 1)[1].split(
            "function marketInsightTrendAnalysis", 1
        )[0]
        self.assertIn('rawRatio === null', helper)
        self.assertIn('rawRatio === undefined', helper)
        self.assertIn('rawRatio === ""', helper)
        self.assertIn('row.ratio_quality === "missing_denominator"', helper)

    def test_only_complete_quality_checked_rows_are_plotted(self):
        helper = HTML.split("function marketInsightStoredConnectRatio", 1)[1].split(
            "function marketInsightTrendAnalysis", 1
        )[0]
        loader = HTML.split("async function openMarketInsightDetail", 1)[1].split(
            "function marketInsightConstituents", 1
        )[0]
        self.assertIn('["complete", "official_aggregate"].includes(row.completeness)', helper)
        self.assertIn("completeness,ratio_quality", loader)
        self.assertIn("marketInsightStoredConnectRatio(row)", loader)
        connect_mapping = loader.split("const connectHistory", 1)[1].split(
            "const currentConnectRatio", 1
        )[0]
        self.assertNotIn("ratioValue(", connect_mapping)

    def test_single_point_fallback_also_requires_an_explicit_stored_ratio(self):
        loader = HTML.split("async function openMarketInsightDetail", 1)[1].split(
            "function marketInsightConstituents", 1
        )[0]
        current_ratio = loader.split("const currentConnectRatio", 1)[1].split(
            "const priceHistory", 1
        )[0]
        self.assertIn("stock?.stockConnectRatio === null", current_ratio)
        self.assertNotIn("marketInsightConnectRatio(stock)", current_ratio)


if __name__ == "__main__":
    unittest.main()
