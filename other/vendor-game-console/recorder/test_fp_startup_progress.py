"""用本导航的原件核对共享启动资源，以及入场空闲和硬超时。"""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from fp_protocol_evidence import ProtocolEvidence
from fp_game_paths import named_archive
from fp_spin_driver import SpinDriver, WindowState
from fp_workspace_capture import launch_gateway


class ReturnGateway(unittest.IsolatedAsyncioTestCase):
    async def test_bounded_resume_keeps_wallet_and_pending_round(self):
        cap=SimpleNamespace(return_gate_row=21)
        card=dict(id='a'*32,batch='b'*32,token='c'*32)
        driver=SimpleNamespace(current=AsyncMock(return_value=True),call=AsyncMock(),
                               display=AsyncMock(),page=SimpleNamespace(evaluate=AsyncMock()))
        state=WindowState(0)
        state.entry_seconds,state.max_reloads=90,2
        async def tick(now):
            return await SpinDriver.follow_return_gateway(driver,card,state,dict(phase='awaiting'),now)
        with patch('fp_spin_driver.window_capture',return_value=cap), patch('fp_spin_driver.actions.reserve',return_value=True):
            self.assertTrue(await tick(1))
            await tick(90)
            driver.page.evaluate.assert_not_called()
            await tick(91)
            cap.return_gate_row=22
            card['token']='d'*32
            await tick(181)
            await tick(271)
            await tick(500)
            self.assertEqual(driver.page.evaluate.await_count,2)
            for call in driver.page.evaluate.await_args_list:
                self.assertTrue(call.args[1]['preserveRound'])
            driver.call.assert_awaited_once()
            self.assertEqual(driver.call.await_args.args[1],'report_issue')
            cap.return_gate_row=0
            self.assertFalse(await tick(501))
            cap.return_gate_row=34
            await tick(502)
            driver.current.return_value=False
            await tick(592)
            self.assertEqual(driver.page.evaluate.await_count,2)


class SharedStartup(unittest.TestCase):
    origin='https://assets.test'
    prefix='/shared/abcdef1234/'
    main='123456789a.abcde.js'

    def test_bound_gateway_is_a_request_fact_not_a_game_document_or_response_body(self):
        row=dict(method='GET',type='document',url='https://fixture.test/entry.html')
        self.assertTrue(launch_gateway(row,True))
        self.assertFalse(launch_gateway(row,False))
        for item in (dict(type='script'),dict(method='POST'),dict(url='https://fixture.test/118/index.html')):
            self.assertFalse(launch_gateway({**row,**item},True))

    def test_archived_mask_1385_stayed_on_gateway(self):
        file=named_archive(Path(__file__).resolve().parents[1]/'game/fp','PG-假面嘉年华')/'manifest.json'
        if not file.exists():self.skipTest('本机无 #1385 原件')
        rows=[r for r in json.loads(file.read_bytes())['rows'] if r.get('fp_batch_id')=='5c46ab46e6a14cbc808130d0059c93a9']
        self.assertEqual(len(rows),2)
        self.assertTrue(all(launch_gateway(r,True) and r['status']==200 and not r.get('fp_rule_entry_row') for r in rows))
        self.assertTrue(all(r['state']=='unavailable' and not r.get('body') for r in rows))

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.evidence=ProtocolEvidence(self.folder,dict(site='tes-110',brand='PG',externalId='110'),'a'*32,'b'*32)
        self.entry=self.row(1,'https://game.test/110/index.html?or=03dvvhwv=whvw&l=en',
                            '<script src="https://assets.test/shared/abcdef1234/index.js"></script>','text/html')
        self.entry['type']='document'

    def row(self,number,name,body,mime='application/javascript',**changes):
        url=name if name.startswith('https://') else self.origin+self.prefix+name
        data=body.encode()
        path=str(number)
        (self.folder/path).write_bytes(data)
        return dict(dict(id=number,url=url,body=path,sha=hashlib.sha256(data).hexdigest(),size=len(data),
                         method='GET',status=200,state='complete',type='script',mime=mime,fp_rule_entry_row=1),**changes)

    def count(self,*rows):
        return self.evidence.shared_startup_count(self.entry,rows)

    def test_requires_new_body_of_declared_script_in_this_navigation(self):
        direct=self.row(2,'index.js','window.boot=true')
        self.assertEqual(self.count(direct,dict(direct,url=direct['url']+'?retry=1')),1)
        for change in (dict(status=404),dict(state='failed'),dict(size=0),dict(method='POST'),dict(mime='text/html'),
                       dict(fp_rule_entry_row=900),dict(url=self.origin+'/ads/index.js'),
                       dict(url='https://other.test'+self.prefix+'index.js')):
            with self.subTest(change=change):
                self.assertEqual(self.count(dict(direct,**change)),0)
        self.assertEqual(self.count(direct,self.row(3,'index.js','other version')),0)

    def test_manifest_must_name_local_version_and_exact_main(self):
        config={'name':'abcdef1234','version':'11.12.0-rc.6','main':self.main}
        index=self.row(2,'index.json',json.dumps(config),'application/json')
        main=self.row(3,self.main,'module.exports=1')
        other=self.row(4,'0000000000.abcde.js','unrelated')
        self.assertEqual(self.count(main,other),0)
        self.assertEqual(self.count(index,main,other),2)
        invalid=self.row(5,'index.json',json.dumps(dict(config,name='wrong')),'application/json')
        self.assertEqual(self.count(invalid,main),0)
        self.assertEqual(self.count(index,invalid,main),0)
        self.assertEqual(self.count(dict(index,url=index['url'].replace('assets.test','other.test')),main),0)

    def test_prior_gameinfo_requires_matching_entry_language_and_file(self):
        shared=self.row(2,self.main,'module.exports=1')
        for entry,gameinfo,asset,expected in (
            (self.entry,True,shared,1),(self.entry,False,shared,0),
            (dict(self.entry,sha='0'*64),True,shared,0),
            (dict(self.entry,url=self.entry['url'].replace('l=en','l=zh')),True,shared,0),
            (self.entry,True,dict(shared,sha='0'*64),0)):
            with self.subTest(expected=expected):
                self.evidence.startup_sources=None
                self.evidence.saved_panels.previous=[(self.folder,entry,[asset],{},dict(checks=dict(gameInfo=gameinfo)))]
                self.assertEqual(self.count(shared),expected)

    def test_progress_survives_protocol_check_without_counting_as_gameinfo(self):
        direct=self.row(2,'index.js','window.boot=true')
        for row in (self.entry,direct):
            row.update(form_request=False,request_headers=[])
        report=self.evidence.analyze(1,2,[self.entry,direct],published_check=False)
        self.assertEqual(report['shared_startup_files'],1)
        self.assertFalse(report['checks']['gameInfo'])


class SharedStartupTimer(unittest.IsolatedAsyncioTestCase):
    async def test_old_navigation_cannot_delay_reload_and_progress_never_exceeds_hard_timeout(self):
        driver=SpinDriver(None,'local',None)
        driver.current=AsyncMock(return_value=True)
        driver.call=AsyncMock(return_value={'phase':'loading'})
        card=dict(id='1'*32,token='2'*32,batch='3'*32)
        run=dict(phase='loading',confirmed=0,entered=False,decision={'action':'reload_entry'},
                 conditions={'activeProtocol':{'entryRow':2}})
        state=WindowState(since=0,stall_seconds=10)
        protocol=SimpleNamespace(navigation=2,entry_files=set(),report=dict(entry_row=1,shared_startup_files=10))
        with patch('fp_spin_driver.window_capture',return_value=SimpleNamespace(protocol=protocol)),patch('fp_spin_driver.actions.reserve',return_value=True):
            self.assertFalse(await driver.follow_gap(card,state,run,1))
            self.assertTrue(await driver.follow_gap(card,state,run,12))
            state=WindowState(since=0,stall_seconds=10)
            protocol.report.update(entry_row=2,shared_startup_files=0)
            for now in range(20,95,8):
                protocol.report['shared_startup_files']+=1
                self.assertFalse(await driver.follow_gap(card,state,run,now))
            protocol.report['shared_startup_files']+=1
            self.assertTrue(await driver.follow_gap(card,state,run,95))
            self.assertEqual(driver.call.await_count,2)
