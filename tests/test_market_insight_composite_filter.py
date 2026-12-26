import pathlib
import subprocess
import unittest


ROOT = pathlib.Path(__file__).parents[1]
SQL = (ROOT / "supabase" / "market-insight-composite-filter.sql").read_text(encoding="utf-8")
CUSTOM_FILTER_SQL = (ROOT / "supabase" / "market-insight-custom-filters.sql").read_text(encoding="utf-8")
HTML = (ROOT / "index.html").read_text(encoding="utf-8")


class MarketInsightCompositeFilterTest(unittest.TestCase):
    def test_every_supported_metric_is_mapped_in_database(self):
        for period in (5, 10, 20, 30, 40, 50):
            self.assertIn(f"u.bias_{period}w_pct", SQL)
            self.assertIn(f"u.bias_speed_{period}w_pct", SQL)
            self.assertIn(f"u.percentile_{period}w_1y", SQL)
            self.assertIn(f"u.percentile_{period}w_2y", SQL)
        for field in (
            "u.excess_one_week_return_pct",
            "u.excess_five_week_return_pct",
            "monthly.excess_return_pct",
            "u.connect_change_5w_pct",
            "u.short_change_5w_pct",
        ):
            self.assertIn(field, SQL)

    def test_database_function_combines_conditions_and_reports_missing_data(self):
        self.assertIn("bool_and(", SQL)
        self.assertIn("missing_condition_count", SQL)
        self.assertIn("abs(e.actual_value - e.expected_value) < 0.005", SQL)
        self.assertIn("current_timestamp at time zone 'Asia/Hong_Kong'", SQL)

    def test_frontend_calls_rpc_instead_of_downloading_weekly_history(self):
        custom_loader = HTML.split("async function loadMarketInsightCustomMetrics()", 1)[1].split(
            "function renderMarketInsightView()", 1
        )[0]
        self.assertIn('/rest/v1/rpc/filter_hk_market_insights', custom_loader)
        self.assertNotIn("hk_market_insight_metrics_weekly?", custom_loader)
        self.assertNotIn("fetchEastmoneyWeeklySeries", custom_loader)

    def test_market_insight_list_reads_precomputed_universe(self):
        loader = HTML.split("function marketInsightUniverseIndexFilter", 1)[1].split(
            "function calculateMarketInsightBiasHistory", 1
        )[0]
        self.assertIn("current_hk_market_insight_filter_universe", loader)
        for period in (5, 30, 40, 50):
            self.assertIn(f"bias_speed_{period}w_pct", loader)
            self.assertIn(f'speed:value("bias_speed_{period}w_pct")', loader)
        for field in ("short_ratio_pct", "short_change_5w_pct", "connect_holding_ratio_pct", "connect_change_5w_pct"):
            self.assertIn(field, loader)
        self.assertNotIn("hk_market_insight_metrics_weekly?", loader)
        self.assertNotIn("hk_short_positions_weekly?", loader)
        self.assertNotIn("hk_stock_connect_holdings_daily?", loader)

    def test_market_insight_initial_load_uses_one_cached_database_universe(self):
        refresh = HTML.split("async function refreshMarketInsight", 1)[1].split(
            "function journalStorageKey", 1
        )[0]
        self.assertEqual(refresh.count("fetchPersistedMarketInsightUniverse("), 1)
        self.assertNotIn("loadLatestMarketInsightRatios", refresh)
        self.assertNotIn("loadPersistedMarketInsightMetrics", refresh)
        self.assertIn("marketInsightUniverseCache", HTML)
        self.assertNotIn("scheduleVisibleMarketInsightRatioRefresh", HTML)

    def test_market_insight_universe_cache_is_available_without_login_prefetch(self):
        self.assertIn('MARKET_INSIGHT_UNIVERSE_STORAGE_KEY = "stockpool.marketInsightUniverse.v2.hsi"', HTML)
        self.assertIn("MARKET_INSIGHT_UNIVERSE_CACHE_MS = 30 * 60 * 1000", HTML)
        self.assertIn("function readCachedMarketInsightUniverse()", HTML)
        self.assertIn("function writeCachedMarketInsightUniverse(rows)", HTML)
        profile_ready = HTML.split("async function afterProfileReady", 1)[1].split(
            "async function init()", 1
        )[0]
        self.assertNotIn('fetchPersistedMarketInsightUniverse("ALL")', profile_ready)
        self.assertIn("function marketInsightSnapshotUniverse", HTML)

    def test_custom_filter_controls_match_rating_filters(self):
        view = HTML.split("function renderMarketInsightView()", 1)[1].split(
            'section class="table-panel horizontal-data-table', 1
        )[0]
        self.assertIn("market-insight-custom-filter-list", view)
        self.assertIn('class="rating-rule ${state.marketInsightCustomActiveIds.includes(filter.id)', view)
        self.assertNotIn("<span>自定义筛选</span>", view)
        self.assertIn('data-action="openMarketInsightCustomFilter"', view)
        self.assertIn('data-action="openMarketInsightCustomManager"', view)
        actions_index = view.index('class="market-insight-custom-filter-actions"')
        rating_main_index = view.index('class="market-insight-rating-main"')
        custom_row_index = view.index('class="market-insight-custom-filter-row"')
        self.assertLess(actions_index, rating_main_index)
        self.assertLess(actions_index, custom_row_index)

    def test_market_insight_inner_scroll_is_taller(self):
        self.assertIn(".market-insight-table .table-scroll { max-height:calc(100vh - 140px); }", HTML)

    def test_custom_filters_can_be_edited_and_require_delete_confirmation(self):
        self.assertIn("function renderMarketInsightCustomManagerModal()", HTML)
        self.assertIn('data-action="editMarketInsightCustomFilter"', HTML)
        self.assertIn('data-action="requestDeleteMarketInsightCustomFilter"', HTML)
        self.assertIn('data-action="confirmDeleteMarketInsightCustomFilter"', HTML)
        self.assertNotIn('data-action="deleteMarketInsightCustomFilter"', HTML)

    def test_custom_filter_definitions_are_persisted_for_each_user(self):
        for field in ("user_id", "name", "conditions", "is_active", "sort_order"):
            self.assertIn(field, CUSTOM_FILTER_SQL)
        self.assertIn("references auth.users(id) on delete cascade", CUSTOM_FILTER_SQL)
        self.assertIn("enable row level security", CUSTOM_FILTER_SQL)
        self.assertIn("user_id = auth.uid()", CUSTOM_FILTER_SQL)
        self.assertIn("grant select, insert, update, delete", CUSTOM_FILTER_SQL)

    def test_frontend_loads_and_mutates_persisted_custom_filters(self):
        self.assertIn("async function loadMarketInsightCustomFilters()", HTML)
        self.assertIn("async function persistMarketInsightCustomFilter(filter)", HTML)
        self.assertIn("async function deletePersistedMarketInsightCustomFilter(filterId)", HTML)
        self.assertIn("/rest/v1/market_insight_custom_filters", HTML)
        self.assertIn("loadMarketInsightCustomFilters()", HTML.split("async function afterProfileReady", 1)[1])

    def test_saved_filters_start_unselected_and_late_results_cannot_reapply(self):
        filters = HTML[HTML.index("const MARKET_INSIGHT_CUSTOM_METRICS"):HTML.index("const MARKET_OVERVIEW_METRIC_ORDER")]
        actions = HTML[HTML.index("async function onAction("):HTML.index("async function loadPortfolioPerformance(")]
        refresh = HTML[HTML.index("async function refreshMarketInsight("):HTML.index("function journalStorageKey(")]
        subprocess.run(["node", "-"], text=True, check=True, input=filters + actions + refresh + """
const assert = require("node:assert/strict");
const MARKET_INSIGHT_BASE_INDEXES = [{id:"large",code:"HSLI"}];
const state = {
  mainView:"pool", session:{access_token:"demo",user:{id:"user"}},
  marketInsightCustomActiveIds:["old"], marketInsightCustomRequestId:0,
  marketInsightIndexId:"large", marketInsightCache:{large:[{rawCode:"0700",primaryIndexId:"large"}]}
};
const render = () => {}, loadMarketTurnover = () => {};
let calls = 0, finish;
async function supabaseRequest(path) {
  if (path.startsWith("/rest/v1/market_insight_custom_filters?")) {
    assert.ok(!path.includes("is_active"));
    return [{id:"saved",name:"短期扩量、空头回补、超额收益",is_active:true,
      conditions:[{metric:"turnoverExpansion",span:"d3"},{metric:"shortChange"},{metric:"excess"}]}];
  }
  assert.equal(path, "/rest/v1/rpc/filter_hk_market_insights");
  calls++;
  return new Promise(resolve => { finish = resolve; });
}
(async () => {
  await loadMarketInsightCustomFilters();
  assert.equal(state.marketInsightCustomFilters.length,1);
  assert.deepEqual(state.marketInsightCustomActiveIds,[]);
  await switchMainView("marketInsight");
  assert.equal(calls,0);
  const pending = onAction({currentTarget:{dataset:{action:"toggleMarketInsightCustomFilter",filterId:"saved"}}});
  assert.deepEqual(state.marketInsightCustomActiveIds,["saved"]);
  assert.equal(calls,1);
  await switchMainView("journal");
  await switchMainView("marketInsight");
  finish([]);
  await pending;
  assert.equal(calls,1);
  assert.deepEqual(state.marketInsightCustomActiveIds,[]);
  assert.equal(state.marketInsightCustomLoading,false);
  assert.equal(state.marketInsightCustomHistory,null);
  assert.equal(state.marketInsightCustomFilters.length,1);
  assert.equal(state.marketInsightRows[0].customFilterMatch,undefined);
})();
""")

    def test_paired_buttons_keep_their_filter_indices_and_scores(self):
        rules = HTML[HTML.index("function marketInsightRating(row)"):HTML.index("function marketTurnoverCell(")]
        subprocess.run(["node", "-"], text=True, check=True, input=rules + r"""
const assert = require("node:assert/strict");
const escapeHtml = value => value;
const rating = marketInsightRating({shortChange5wPct:-1, connectChange5wPct:2, turnover:{d3:-3,d10:4}});
assert.equal(rating.score,2);
const active = rating.rules.flatMap((match,i) => match ? [i] : []);
const html = renderMarketInsightRuleFilters(active, rating.rules.map(Number));
const groups = [...html.matchAll(/<div class="market-insight-rule-pair">(.*?)<\/div>/g)];
const labels = groups.map(group => [...group[1].matchAll(/data-arrow="(.)" aria-hidden="true"><svg.*?<\/svg><\/span><span>(.+?)<\/span>/g)]
    .map(([,icon,label]) => icon + label));
assert.deepEqual(labels, [["↗空头平仓","↘空头加空"],["↗港股通增持","↘港股通减持"],
    ["↗3日扩量","↘3日缩量"],["↗10日扩量","↘10日缩量"]]);
assert.deepEqual([...html.matchAll(/data-rule-index="(\d+)" aria-pressed="true"/g)].map(m=>Number(m[1])), [3,4,9,8]);
""")

    def test_rating_copy_and_motto_are_in_requested_rows(self):
        view = HTML.split("function renderMarketInsightView()", 1)[1].split(
            'section class="table-panel horizontal-data-table', 1
        )[0]
        refresh_index = view.index('data-action="refreshMarketInsight"')
        motto_index = view.index('class="market-insight-rating-motto"')
        score_row_index = view.index('class="market-insight-rating-filter-row market-insight-rating-score-row"')
        standard_index = view.index('class="market-insight-rating-standard"')
        self.assertLess(refresh_index, motto_index)
        self.assertLess(score_row_index, standard_index)


if __name__ == "__main__":
    unittest.main()
