"""补抓规则菜单时，核对完整回合来源和静态版本选择。"""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import fp_protocol_evidence  # 将项目内的转换器置入本机模块搜索路径。
from fp_sources import select_rows


class SelectionTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        (self.root/'bodies').mkdir()
        self.rows=[]
        self.ids=[]

    def add(self,sid,path,data,mime,kind,method):
        raw=data.encode() if isinstance(data,str) else json.dumps(data).encode()
        sha=hashlib.sha256(raw).hexdigest()
        body='bodies/'+sha+'.bin'
        (self.root/body).write_bytes(raw)
        self.rows.append(dict(id=len(self.rows)+1, fp_row_id=1+sum(r['fp_batch_id']==sid for r in self.rows),
            fp_batch_id=sid, started='2026-11-28T0'+str(self.ids.index(sid))+':00:00Z',
            url='https://fixture.test'+path, body=body, method=method, mime=mime, type=kind, sha256=sha,
            status=200, size=len(raw), state='complete', request_headers=[]))

    def window(self,digit,wins,*,script='original()',menu=False,continuous_wallet=False):
        sid=digit*32
        self.ids.append(sid)
        self.add(sid,'/108/index.html','<canvas></canvas><script src="game.js"></script>','text/html','document','GET')
        self.add(sid,'/108/game.js',script,'text/javascript','script','GET')
        if menu:
            self.add(sid,'/108/rules.json','{}','application/json','xhr','GET')
        def post(path,dt):
            self.add(sid,path,dict(dt=dt,err=None),'application/json','xhr','POST')
        post('/web-api/auth/session/v2/verifyOperatorPlayerSession',dict(gm=[dict(gid=108)],geu='game-api/test/'))
        def spin(i,win,stake):
            return dict(sid=str(i),psid=str(i),rl=[1,1,2],cs=1,ml=1,st=1,nst=1,tb=stake,tw=win,
                        blb=100,blab=100-stake,bl=100-stake+win)
        post('/game-api/test/v2/GameInfo/Get',dict(cs=[1],ml=[1],ls=dict(si=spin(1,0,0))))
        balance=100
        for i,win in enumerate(wins,2):
            step=spin(i,win,1)
            if continuous_wallet:
                step.update(blb=balance,blab=balance-1,bl=balance-1+win)
                balance=step['bl']
            post('/game-api/test/v2/Spin',dict(si=step))
        return sid

    def add_open_round(self,sid):
        step=dict(sid='10',psid='10',rl=[1,1,2],cs=1,ml=1,st=1,nst=21,tb=1,tw=0,blb=100,blab=99,bl=99)
        def add(data):
            self.add(sid,'/game-api/test/v2/Spin',dict(dt=dict(si=data),err=None),'application/json','xhr','POST')
        add(step)
        add(dict(step,sid='11',st=21,tb=0,blb=99))
        return step,add

    def test_only_unfinished_last_round_is_omitted_from_converter_input(self):
        sid=self.window('a',[0,2]*4,continuous_wallet=True)
        self.add_open_round(sid)
        self.add(sid,'/108/help.json','{}','application/json','xhr','GET')
        rows,meta=self.select()
        self.assertEqual(meta['round_session'],sid)
        self.assertEqual(meta['ranked_sample_steps'],8)
        self.assertEqual(meta['unfinished_tail'],dict(steps=2,pending_requests=0,first_spin_row=13,last_spin_row=14))
        self.assertEqual(sum(r['url'].endswith('/Spin') for r in rows),8)
        self.assertEqual(sum(r['url'].endswith('/Spin') for r in self.rows),10)
        self.assertIn(self.rows[-1],rows)

        self.add(sid,'/game-api/test/v2/Spin','','','xhr','POST')
        self.rows[-1].update(state='unavailable',status=None,size=0,error='停止时请求未完成，未能取得完整响应。')
        del self.rows[-1]['body'],self.rows[-1]['sha256']
        rows,meta=self.select()
        self.assertEqual(meta['unfinished_tail'],dict(steps=2,pending_requests=1,first_spin_row=13,last_spin_row=16))
        self.assertNotIn(self.rows[-1],rows)
        self.assertEqual(sum(r['url'].endswith('/Spin') for r in rows),8)

    def test_ambiguous_or_broken_chain_is_never_trimmed(self):
        self.window('a',[0,2]*4)
        sid=self.window('b',[0,2]*4,continuous_wallet=True)
        step,add=self.add_open_round(sid)
        count=len(self.rows)
        for wrong in (dict(sid='12',st=22,tb=0,blb=99), # 前一步期待 21
                      dict(sid='12',psid='12',blb=99,blab=98,bl=98), # 中间断链
                      dict(sid='11',st=21,tb=0,blb=99,tw=1,bl=100), # 同一编号回包冲突
                      dict(sid='12',st=21,tb=0,blb=90,blab=90,bl=90), # 跨步钱包不连续
                      dict(sid='12',st=21,tb=0,blb=99,blab=99,bl=100)): # 单步余额不符
            with self.subTest(wrong=wrong):
                del self.rows[count:]
                add(dict(step,**wrong))
                rows,meta=self.select()
                self.assertEqual(meta['round_session'],'a'*32)
                self.assertIsNone(meta['unfinished_tail'])
        del self.rows[count:]
        add(dict(step,sid='12'))
        self.rows[-1].update(status=503,state='failed')
        self.assertEqual(self.select()[1]['round_session'],'a'*32)

    def select(self, **archive):
        return select_rows(dict(target_game=dict(site='tes-108',externalId='108',brand='PG',name='Test'),
                                rows=self.rows,fp_archive=dict(version=1,session_ids=self.ids,**archive)),self.root)

    def test_only_matching_game_rule_can_join_another_windows_rounds(self):
        spin_window = self.window('a',[0,2]*8)
        menu_window = self.window('b',[],menu=True)
        path = '/web-api/game-proxy/v2/GameRule/Get'
        self.add(menu_window,path,dict(dt=dict(rtp=96),err=None),'application/json','xhr','POST')
        response = self.rows[-1]
        for gid, host, wanted in [('108','fixture.test',True),('3','fixture.test',False),('108','elsewhere.test',False)]:
            with self.subTest(gid=gid,host=host):
                raw=('gid='+gid).encode()
                sha=hashlib.sha256(raw).hexdigest()
                (self.root/'bodies'/(sha+'.bin')).write_bytes(raw)
                response.update(url='https://'+host+path,fp_request_body_sha256=sha,fp_rule_entry_row=1)
                rows,meta=self.select(objects={sha:len(raw)})
                self.assertEqual(response in rows,wanted)
                self.assertEqual(meta['menu_rule_session'],menu_window if wanted else None)
                self.assertEqual({r['fp_batch_id'] for r in rows if r['url'].endswith('/Spin')},{spin_window})

    def test_empty_archived_window_is_explicitly_excluded_not_a_sample(self):
        valid=self.window('a',[0,2]*4)
        empty='b'*32
        self.ids.append(empty)
        header=dict(target_game=dict(site='tes-108',externalId='108',brand='PG',name='Test'),
                    rows=self.rows,fp_archive=dict(version=1,session_ids=self.ids))
        groups=[]
        _,meta=select_rows(header,self.root,related=groups)
        self.assertEqual(meta['round_session'],valid)
        self.assertEqual(meta['empty_sessions'],[empty])
        rejected=[g for g in groups if g['excluded']]
        self.assertEqual(len(rejected),1)
        self.assertIsNone(rejected[0]['opening_row'])
        self.assertFalse(rejected[0]['primary'])
        self.assertEqual(rejected[0]['rows'],[])

    def test_related_requires_matching_main_and_unchanged_static_assets(self):
        old=self.window('a',[0,2]*4,script='old()')
        same=self.window('b',[0,2]*4)
        latest=self.window('c',[0,2]*4)
        for row in self.rows:
            if row['url'].endswith('/game.js'):
                row['url']='https://fixture.test/108/assets/main/index.demo.js'
        header=dict(target_game=dict(site='tes-108',externalId='108',brand='PG',name='Test'),
                    rows=self.rows,fp_archive=dict(version=1,session_ids=self.ids))
        groups=[]
        select_rows(header,self.root,related=groups)
        self.assertEqual([not g['excluded'] for g in groups],[False,True,True])
        self.assertFalse(groups[0]['rows'])
        self.assertEqual({g['rows'][0]['fp_batch_id'] for g in groups[1:]},{same,latest})
        self.assertNotEqual(old,same)

    def test_newest_menu_and_old_compatible_complete_rounds(self):
        old=self.window('a',[0,2]*4)
        latest=self.window('b',[0],menu=True)
        rows,meta=self.select()
        self.assertEqual((meta['startup_session'],meta['round_session'],meta['ranked_sample_steps']),(latest,old,8))
        self.assertTrue(any(r['url'].endswith('/rules.json') for r in rows))
        self.assertEqual({r['fp_batch_id'] for r in rows if r['method']=='POST'},{old})

    def test_prefers_same_version_complete_sample_with_a_needed_feature(self):
        earlier=self.window('a',[0,9]*4)
        longest=self.window('b',[0,2]*8,menu=True)
        # 专属玩法用 9 的样本作标记，覆盖两个真实归档批次之间的选择，不拼接回包。
        def gaps(slug,steps):
            return [] if any(s['tw']==9 for s in steps) else ['缺少特殊奖励']
        with patch.dict('original_payout_audit.GAMES',{('test','v2'):('test','test')}), \
             patch('original_payout_audit.missing_original_features',side_effect=gaps):
            rows,meta=self.select()
            self.assertEqual((meta['startup_session'],meta['round_session'],meta['ranked_sample_steps']),(longest,earlier,8))
            self.assertEqual({r['fp_batch_id'] for r in rows if r['method']=='POST'},{earlier})

    def test_shared_path_different_bytes_and_separate_short_sessions(self):
        self.window('a',[0,2]*9,script='old()')
        first=self.window('b',[0,2]*2)
        latest=self.window('c',[0],menu=True)
        rows,meta=self.select()
        self.assertEqual((meta['startup_session'],meta['round_session'],meta['ranked_sample_steps']),(latest,first,4))
        self.assertEqual(sum(r['url'].endswith('/Spin') for r in rows),4)

    def test_only_exact_external_tag_manager_can_differ(self):
        old=self.window('a',[0,2]*4)
        self.add(old,'/gtm.js','revision1','text/javascript','script','GET')
        first=self.rows[-1]
        latest=self.window('b',[],menu=True)
        self.add(latest,'/gtm.js','revision2','text/javascript','script','GET')
        last=self.rows[-1]
        for url,expected in [('https://www.googletagmanager.com/gtm.js?id=container',old),
                             ('https://fixture.test/gtm.js',latest),
                             ('https://www.googletagmanager.com/other.js',latest),
                             ('https://www.googletagmanager.com.example.test/gtm.js',latest)]:
            with self.subTest(url=url):
                first['url']=last['url']=url
                rows,meta=self.select()
                self.assertEqual(meta['round_session'],expected)
                self.assertIn(last,rows)
                self.assertNotIn(first,rows)
