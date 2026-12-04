import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from playwright.async_api import async_playwright
from fp_targeted_menu import SCROLL_PANEL, apply_plan, apply_visible_visits


class TargetWatchTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.folder=self.root/'capture'
        (self.folder/'bodies').mkdir(parents=True)
        self.plan=dict(game='tes-110',family='origin',source_window='first',entry_sha256='a'*64,
                       url='https://assets.example.test/shared/v/menu.json')
        (self.root/'定向菜单补录.json').write_text(json.dumps(self.plan),'utf8')
        db=sqlite3.connect(self.root/'worklist.sqlite')
        db.executescript("""CREATE TABLE queue_slots(window_id,batch_id,source_id);
            CREATE TABLE queue_items(batch_id,game_id,family);
            INSERT INTO queue_items VALUES('parent','tes-110','origin'),('new','tes-110','origin'),
                ('grandchild','tes-110','origin'),('unrelated','tes-110','other');
            INSERT INTO queue_slots VALUES('first','parent',NULL),('newwin','new','first'),('otherwin','parent','another'),
                ('after-failed-entry','grandchild','newwin'),('wrong-family','unrelated','first');""")
        db.close()

    def report(self,rows,**overrides):
        r=dict(game_id='tes-110',window_id='newwin',entry_sha256='a'*64,entry_row=10,round_open=False,
               reused_panels={'rules':{'old':True}},checks={'gameInfo':True},
               rule_readiness={'status':'ready','action':'ready'})
        r.update(overrides);apply_plan(r,rows,self.folder,self.root)
        return r

    def test_only_next_window_and_same_version(self):
        self.assertNotIn('targeted_menu',self.report([],window_id='otherwin'))
        self.assertNotIn('targeted_menu',self.report([],window_id='first'))
        self.assertNotIn('targeted_menu',self.report([],window_id='wrong-family'))
        self.assertTrue(self.report([],window_id='after-failed-entry')['targeted_menu']['matched_version'])
        self.assertNotIn('targeted_menu',self.report([],game_id='tes-999'))
        self.assertEqual(self.report([],entry_sha256='b'*64)['rule_readiness']['action'],'review')
        self.assertEqual(self.report([])['reused_panels'],{})
        self.assertEqual(self.report([])['rule_readiness']['panels'],['rules','paytable'])
        self.assertNotEqual(self.report([],round_open=True)['rule_readiness']['action'],'open_panels')

    def test_plan_updates_without_restarting(self):
        plan_path=self.root/'定向菜单补录.json'
        plan_path.unlink()
        self.assertNotIn('targeted_menu',self.report([]))
        plan_path.write_text(json.dumps(self.plan),'utf8')
        self.assertIn('targeted_menu',self.report([]))
        plan_path.write_text(json.dumps({**self.plan,'family':'other'}),'utf8')
        self.assertNotIn('targeted_menu',self.report([]))

    def test_current_exact_body_and_actual_scroll(self):
        raw=b'{"messages":["Game Rules"]}'
        path=self.folder/'bodies/012.json';path.write_bytes(raw)
        row=dict(id=12,url=self.plan['url'],status=200,body='bodies/012.json',size=len(raw),
                 sha=hashlib.sha256(raw).hexdigest(),method='GET')
        for change in ({'id':9},{'status':403},{'size':0},{'sha':'c'*64},{'url':'https://else.example.test/shared/v/menu.json'}):
            self.assertIsNone(self.report([{**row,**change}])['targeted_menu']['resource'])
        ready=self.report([row])
        self.assertEqual(ready['targeted_menu']['resource'],dict(row=12,bytes=len(raw),sha256=row['sha']))
        previous={'rules':{'entry':9,'pages':2}}
        self.assertEqual(apply_visible_visits(ready,previous)['rule_readiness']['panels'],['rules','paytable'])
        proof={'rules':{'entry':10,'pages':3},'paytable':{'entry':10,'pages':1}}
        self.assertEqual(apply_visible_visits(ready,proof)['rule_readiness']['action'],'ready')
        path.write_bytes(b'{"partial"')
        self.assertIsNone(self.report([row])['targeted_menu']['resource'])
        error=b'{"error":"Not authorized"}'
        path.write_bytes(error)
        self.assertIsNone(self.report([{**row,'size':len(error),'sha':hashlib.sha256(error).hexdigest()}])['targeted_menu']['resource'])


class ScrollTests(unittest.IsolatedAsyncioTestCase):
    async def test_scrolls_only_the_owned_panel(self):
        async with async_playwright() as pw:
            browser=await pw.chromium.launch()
            try:
                page=await browser.new_page()
                await page.set_content('<div style="height:900px"></div><div id="p" style="height:100px;overflow:auto"><div style="height:430px">Rules</div></div>')
                await page.evaluate("p.onscroll=()=>window.farthest=Math.max(window.farthest||0,p.scrollTop)")
                panel=await page.evaluate_handle("()=>({rules:{element:p,ready:true,evidenceText:'Rules'}})")
                stats=await panel.evaluate(SCROLL_PANEL,'rules')
                self.assertGreater(stats['pages'],1);self.assertEqual(stats['scroll_areas'],1)
                self.assertEqual(await page.evaluate('[window.scrollY,p.scrollTop,window.farthest]'),[0,0,330])
            finally:
                await browser.close()
