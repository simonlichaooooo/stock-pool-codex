import subprocess
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parents[1] / "index.html").read_text()


def block(start, end):
    return HTML[HTML.index(start):HTML.index(end, HTML.index(start))]


SCRIPT = """
const assert = require('node:assert/strict');
const MARKET_INSIGHT_WATCHLIST_STORAGE_PREFIX = 'watch.';
const state = {session:{user:{id:'one'},access_token:'local-demo'},marketInsightWatchlistRevision:0,marketInsightCache:{},marketInsightWatchlistCodes:[]};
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
    return saveMarketInsightWatchChange('0700', mode, text, notes[index], notes);
}
"""


class WatchNotesTests(unittest.TestCase):
    def run_script(self, script):
        subprocess.run(["node", "-"], input=SCRIPT + "(async()=>{\n" + script + "\n})().catch(e=>{console.error(e);process.exitCode=1});", text=True, check=True)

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
assert.equal(renderMarketInsightWatchNotes('9988').replace(/<[^>]+>/g,'').trim(), '+ 添加');
await save('watch', 'first');
await save('add', 'second');
await save('edit', '<script>', 1);
state.session.user.id = 'two';
loadMarketInsightWatchlist();
assert.deepEqual(state.marketInsightWatchlistCodes, []);
assert.deepEqual(state.marketInsightWatchlistNotes, {});
state.session.user.id = 'one';
loadMarketInsightWatchlist();
assert.deepEqual(state.marketInsightWatchlistCodes, ['9988','0700']);
assert.deepEqual(state.marketInsightWatchlistNotes['0700'].map(n=>n.text), ['second','<script>']);
assert.ok(renderMarketInsightWatchNotes('0700').includes('&lt;script&gt;'));
await save('delete');
assert.equal(state.marketInsightWatchlistNotes['0700'].length, 1);
await save('delete');
assert.ok(isMarketInsightWatchlisted('0700'));
await save('add', 'another');
await save('remove');
assert.deepEqual(readMarketInsightWatchlist().codes, ['9988']);
loadMarketInsightWatchlist();
await save('watch','new');
assert.deepEqual(state.marketInsightWatchlistNotes['0700'].map(x=>x.text),['new','another']);
""")

    def test_dates_and_empty_first_note(self):
        self.run_script("""
loadMarketInsightWatchlist();
await save('watch');
assert.ok(isMarketInsightWatchlisted('0700'));
assert.match(renderMarketInsightWatchNotes('0700'), /data-mode="add"/);
await save('add', 'today');
const today = localDateTimeMinuteValue().slice(0,10);
assert.ok(renderMarketInsightWatchNotes('0700').includes('>'+today.slice(5)+'</time>'));
const saved = readMarketInsightWatchlist();
const previous = (new Date().getFullYear()-1)+'-12-31';
saved.notes['0700'][0].date=previous;
writeJson('watch.one', saved);
loadMarketInsightWatchlist();
await save('edit', 'new text');
assert.ok(renderMarketInsightWatchNotes('0700').includes('>'+previous+'</time>'));
""")

    def test_storage_failure_and_stale_tab(self):
        self.run_script("""
loadMarketInsightWatchlist();
await save('watch', 'original');
const saved = readMarketInsightWatchlist();
saved.notes['0700'][0].text='updated elsewhere';
writeJson('watch.one', saved);
await assert.rejects(save('remove'), /其他页面/);
loadMarketInsightWatchlist();
localStorage.setItem = () => { throw Error('quota'); };
await assert.rejects(save('delete'), /保存失败/);
assert.equal(state.marketInsightWatchlistNotes['0700'][0].text,'updated elsewhere');
""")

    def test_sync_merges_legacy_and_does_not_resurrect_deleted_notes(self):
        self.run_script("""
state.session.access_token = 'online';
let db = {revision:3,codes:['0700','9988'],notes:{'0700':[
    {id:'shared',text:'cloud',date:'2025-03-11'}
]}};
let writes=0, conflict=false;
global.supabaseRequest = async (path, options={})=>{
    if (!options.method) return db ? [structuredClone(db)] : [];
    writes++;
    const body=JSON.parse(options.body);
    if (!db) {
        assert.equal(options.method,'POST');
        assert.equal(body.user_id,state.session.user.id);
    } else {
        assert.equal(options.method,'PATCH');
        assert.ok(path.includes('revision=eq.'+db.revision));
        if(conflict) return [];
    }
    db={...body,revision:(db?.revision||0)+1};
    return [structuredClone(db)];
};
writeJson('watch.one',{codes:['0700','0001'],notes:{'0700':[
    {id:'old',text:'old note',date:'2024-01-02'},
    {id:'shared',text:'stale',date:'2025-03-11'}
]}});
loadMarketInsightWatchlist();
assert.ok(await syncMarketInsightWatchlist());
assert.deepEqual(db.codes,['0700','9988','0001']);
assert.deepEqual(db.notes['0700'].map(n=>n.text),['cloud','old note']);
assert.equal(db.notes['0700'][1].date,'2024-01-02');
assert.equal(writes,1);
await syncMarketInsightWatchlist();
assert.equal(writes,1);
await save('edit','edited',1);
assert.equal(db.notes['0700'][1].text,'edited');
const cache=storage.get('watch.one');
await save('delete','',1);
storage.set('watch.one',cache);
loadMarketInsightWatchlist();
await syncMarketInsightWatchlist();
assert.equal(state.marketInsightWatchlistNotes['0700'].length,1);
assert.equal(db.notes['0700'].length,1);
await save('remove');
assert.ok(!db.codes.includes('0700'));
assert.equal(db.notes['0700'][0].text,'cloud');
storage.clear();
await syncMarketInsightWatchlist();
assert.deepEqual(state.marketInsightWatchlistCodes,['9988','0001']);
await save('watch');
assert.equal(db.notes['0700'][0].text,'cloud');
db=null;
state.marketInsightWatchlistRevision=0;
state.session.user.id='two';
loadMarketInsightWatchlist();
await save('watch','first');
assert.equal(db.notes['0700'][0].text,'first');
conflict=true;
await assert.rejects(save('edit','stale'),/其他设备/);
assert.equal(state.marketInsightWatchlistNotes['0700'][0].text,'first');
conflict=false;
localStorage.setItem=()=>{throw Error('quota')};
await save('add','second');
assert.equal(state.marketInsightWatchlistNotes['0700'][0].text,'second');
assert.equal(db.notes['0700'][0].text,'second');
""")

    def test_no_local_only_success_and_no_stale_account_import(self):
        self.run_script("""
state.session.access_token = 'online';
writeJson('watch.one',['0700']);
loadMarketInsightWatchlist();
global.supabaseRequest=async()=>{throw Error('PGRST205')};
await assert.rejects(save('add','missing'),/market-insight-watchlists.sql/);
assert.deepEqual(readJson('watch.one'),['0700']);
global.supabaseRequest=async(path,options)=>{
    if(options) throw Error('offline');
    return [];
};
await assert.rejects(save('add','offline'),/同步失败/);
assert.deepEqual(readJson('watch.one'),['0700']);
let finish;
global.supabaseRequest = ()=>new Promise(resolve=>{finish=resolve});
const pending=syncMarketInsightWatchlist();
state.session.user.id='two';
loadMarketInsightWatchlist();
finish([{revision:2,codes:['9988'],notes:{}}]);
assert.equal(await pending,false);
assert.deepEqual(state.marketInsightWatchlistCodes,[]);
assert.equal(storage.has('watch.two'),false);
""")
