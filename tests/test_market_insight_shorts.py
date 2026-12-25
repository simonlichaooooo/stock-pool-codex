import importlib.util
from datetime import date
from pathlib import Path
import subprocess
import unittest
from unittest import mock

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location('short_refresh', ROOT / 'scripts/refresh-market-shorts.py')
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)


class ShortRefreshTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = {
            "marketOverview":{"scopes":{"all":{"metrics":{"short":{"asOf":"2026-09-25"}}}}},
            "constituents":{"indexes":{"large":{"members":[{"code":i} for i in range(1, 24)]}}},
        }

    def test_refreshes_missing_weeks_and_batches_ratios(self):
        client = mock.Mock()
        client.rpc.return_value = {"short_updated": 2}
        latest = date(2026, 12, 18)
        with mock.patch.object(M.ingest, "sfc_csv_links", return_value=[(latest, "url")]), \
                mock.patch.object(M.ingest, "ingest_short_positions") as ingest:
            self.assertEqual(M.refresh(client, self.snapshot, date(2026, 12, 25)), latest)
            ingest.assert_called_once_with(client, date(2026, 9, 26), latest, latest_only=False, pause=0.2)
            codes = [call.args[1]["p_stock_codes"] for call in client.rpc.call_args_list]
            self.assertEqual(list(map(len, codes)), [10,10,3])
            self.assertEqual(codes[0][0], "00001")

    def test_only_backfill_missing_days_confirmed_by_the_exchange(self):
        client = mock.Mock()
        client._request.return_value = []
        days = [date(2026, 10, d) for d in (1, 2, 3)]
        self.snapshot["stockConnect"] = {"asOf":"2026-10-03", "recentCoverage":[]}
        session = mock.Mock()
        session.fetch.side_effect = [(date(2026, 9, 30), {}), (days[1], {"00700":{"shares":120}})]
        with mock.patch.object(M.ingest, "date_range", return_value=days), \
                mock.patch.object(M.ingest, "HkexSouthboundSession", return_value=session), \
                mock.patch.object(M, "refresh_ratios") as ratios:
            M.repair_connect_gaps(client, self.snapshot)
            self.assertEqual(session.fetch.call_count, 2)
            self.assertEqual(client.upsert.call_count, 2)
            self.assertEqual(client.upsert.call_args.args[1][0]["holding_date"], "2026-10-02")
            ratios.assert_called_once_with(client, self.snapshot, {"00700"})

    def test_missing_and_zero_short_positions_stay_distinct(self):
        html = (ROOT / "index.html").read_text()
        def function(start, end):
            return html[html.index(start):html.index(end, html.index(start))]
        source = function("function applyMarketInsightSnapshot(", "async function loadMarketInsightSnapshot(")
        source += function("function marketInsightShortRatio(", "function marketInsightShortChangeCell(")
        source += function("function applyPersistedMarketInsightUniverse(", "function calculateMarketInsightBiasHistory(")
        subprocess.run(["node", "-e", source + """
const assert = require("node:assert/strict");
const state = {}, MARKET_INSIGHT_BASE_INDEXES = [], marketInsightIssuedShares = () => 100;
const marketInsightConstituents = () => ["0001","0002","0003"].map(rawCode=>({rawCode}));
applyMarketInsightSnapshot({shortPositions:{ratiosIncluded:true,byCode:{
  "0001":{shares:0,ratio:0,change5w:-1},"0002":{shares:5,ratio:null}
}}});
const old = state.marketInsightRows.map(r=>({stock_code:"0"+r.rawCode,short_ratio_pct:9,short_change_5w_pct:4}));
const rows = applyPersistedMarketInsightUniverse(state.marketInsightRows,old,"ALL");
assert.deepEqual(rows.map(marketInsightShortRatio),[0,null,null]);
assert.deepEqual(rows.map(r=>r.shortChange5wPct),[-1,null,null]);
"""], check=True)
