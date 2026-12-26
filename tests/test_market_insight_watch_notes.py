import subprocess
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parents[1] / "index.html").read_text()


def block(start, end):
    return HTML[HTML.index(start):HTML.index(end, HTML.index(start))]


SCRIPT = """
const assert = require('node:assert/strict');
const MARKET_INSIGHT_WATCHLIST_STORAGE_PREFIX = 'watch.';
const state = {session:{user:{id:'one'}},marketInsightCache:{},marketInsightWatchlistCodes:[]};
const storage = new Map();
const localStorage = {
    getItem(key) { return storage.get(key); },
    setItem(key, value) { storage.set(key, value); }
};
""" + block("function id(prefix)", "function normalizeThemeId") + block(
    "function escapeHtml(value)", "function maskEmail"
) + block("function localDateTimeMinuteValue", "function portfolioTradeSign") + block(
    "function marketInsightWatchlistStorageKey", "function renderMarketInsightWatchChange"
) + """
function save(mode, text='', index=0) {
    const notes = state.marketInsightWatchlistNotes['0700'] || [];
    saveMarketInsightWatchChange('0700', mode, text, notes[index], notes);
}
"""


class WatchNotesTests(unittest.TestCase):
    def run_script(self, script):
        subprocess.run(["node", "-"], input=SCRIPT + script, text=True, check=True)

    def test_stock_name_spans_both_rows(self):
        view = block("function renderMarketInsightView()", "function applyMarketInsightSnapshot")
        self.assertIn("""index.id === "watchlist" ? ' rowspan="2"'""", view)
        self.run_script("""
loadMarketInsightWatchlist();
assert.match(renderMarketInsightWatchNotes('0700'), /colspan="10"/);
""")

    def test_existing_list_multiple_notes_and_account_isolation(self):
        self.run_script("""
writeJson('watch.one', ['9988','9988']);
loadMarketInsightWatchlist();
assert.deepEqual(state.marketInsightWatchlistCodes, ['9988']);
assert.match(renderMarketInsightWatchNotes('9988'), /暂无备注/);
save('watch', 'first');
save('add', 'second');
save('edit', '<script>', 1);
state.session.user.id = 'two';
loadMarketInsightWatchlist();
assert.deepEqual(state.marketInsightWatchlistCodes, []);
assert.deepEqual(state.marketInsightWatchlistNotes, {});
state.session.user.id = 'one';
loadMarketInsightWatchlist();
assert.deepEqual(state.marketInsightWatchlistCodes, ['9988','0700']);
assert.deepEqual(state.marketInsightWatchlistNotes['0700'].map(n=>n.text), ['second','<script>']);
assert.ok(renderMarketInsightWatchNotes('0700').includes('&lt;script&gt;'));
save('delete');
assert.equal(state.marketInsightWatchlistNotes['0700'].length, 1);
save('delete');
assert.ok(isMarketInsightWatchlisted('0700'));
save('add', 'another');
save('remove');
assert.deepEqual(readMarketInsightWatchlist().codes, ['9988']);
assert.equal(readMarketInsightWatchlist().notes['0700'], undefined);
""")

    def test_dates_and_empty_first_note(self):
        self.run_script("""
loadMarketInsightWatchlist();
save('watch');
assert.ok(isMarketInsightWatchlisted('0700'));
assert.match(renderMarketInsightWatchNotes('0700'), /data-mode="add"/);
save('add', 'today');
const today = localDateTimeMinuteValue().slice(0,10);
assert.ok(renderMarketInsightWatchNotes('0700').includes('>'+today.slice(5)+'</time>'));
const saved = readMarketInsightWatchlist();
const previous = (new Date().getFullYear()-1)+'-12-31';
saved.notes['0700'][0].date=previous;
writeJson('watch.one', saved);
loadMarketInsightWatchlist();
save('edit', 'new text');
assert.ok(renderMarketInsightWatchNotes('0700').includes('>'+previous+'</time>'));
""")

    def test_storage_failure_and_stale_tab(self):
        self.run_script("""
loadMarketInsightWatchlist();
save('watch', 'original');
const saved = readMarketInsightWatchlist();
saved.notes['0700'][0].text='updated elsewhere';
writeJson('watch.one', saved);
assert.throws(()=>save('remove'), /其他页面/);
loadMarketInsightWatchlist();
localStorage.setItem = () => { throw Error('quota'); };
assert.throws(()=>save('delete'), /保存失败/);
assert.equal(state.marketInsightWatchlistNotes['0700'][0].text,'updated elsewhere');
""")
