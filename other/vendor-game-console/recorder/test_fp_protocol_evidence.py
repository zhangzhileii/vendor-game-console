"""验证同一次真实协议结构的证据，不用 Spin 点击数代替结算。"""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from hashlib import sha256

from fp_protocol_evidence import ProtocolEvidence, capture_codec
from capture_round_audit import fixed_line_coverage
import capture_runtime


class ConquestFreeTests(unittest.TestCase):
    def test_ganesha_position_version_and_conflict(self):
        from pg_capture import _ganesha_positions
        source = dict(sha256='6cf2de575bc946e6e96095d7347c89633174aab52aca1067f377285e41926f68')
        types = dict(GaneshaFortuneRespin=dict(fields=dict(espt=dict(
            id=2, type='PositionTransformation', keyType='int32'))))
        _ganesha_positions(75, types, dict(sha256='0'*64))
        _ganesha_positions(76, types, source)
        self.assertNotIn('PositionTransformation', types)
        _ganesha_positions(75, types, source)
        fields = types['PositionTransformation']['fields']
        self.assertEqual([fields[k]['id'] for k in ('op','np')], [1,2])
        fields['op']['id'] = 9
        with self.assertRaises(ValueError):
            _ganesha_positions(75, types, source)

    def test_transition_and_invalid_values(self):
        from offline_samples import _conquest_free
        # 击败后当前生命值可短暂为负，同时返回下一只的初始生命值。
        fs = dict(s=8, ts=14, aw=2.4, lwa=0, wa=.2, nosa=0, m=2, nm=4,
                  w=dict(mhp=6, hp=-1, hpc=-4), war=dict(mhp=8, hp=8, hpc=0))
        self.assertEqual(_conquest_free(fs), fs)
        for change in (dict(war=None), dict(s=15), dict(extra=1),
                       dict(w=dict(mhp=6, hp=9, hpc=0)), dict(war=dict(hp=1))):
            with self.assertRaises(ValueError):
                _conquest_free({**fs, **change})


class MonkeyCascadeTests(unittest.TestCase):
    def test_free_spin_resets_only_its_own_cascade(self):
        from pg_player_selection import check_monkey_cascade as check
        start=dict(psid='1',st=21,nst=22)
        first=dict(psid='1',st=22,nst=22,cascade_index=1)
        second=dict(first,cascade_index=2,nst=21)
        check(start,first)
        check(first,second)
        check(start,first)
        for old,new in ((None,first),(start,second),(first,first),
                        (first,dict(second,psid='2')),(second,first)):
            with self.assertRaises(ValueError):
                check(old,new)

    def test_observed_field_is_bound_to_game_and_script(self):
        from pg_capture import capture_codec
        import pg_capture
        digest='1103504abc358254adbdb76d565f84a64e8c0713c5fb8d867734a24d9282ab89'
        def load(gid,sha):
            fields={k:dict(id=i+1,type=kind) for i,(k,kind) in enumerate([
                ('sid','string'),('psid','string'),('st','int32'),('nst','int32'),
                ('cs','double'),('ml','int32'),('bl','double')])}
            fields.update(rl=dict(id=8,type='int32',rule='repeated'),
                          fstc=dict(id=9,keyType='int32',type='int32'))
            types=dict(Spin=dict(fields=fields),GameInfo=dict(fields={}))
            with patch.object(pg_capture,'load_types',return_value=(types,dict(sha256=sha))):
                return capture_codec(None,None,gid,'v4',{True})[:2]
        codec,source=load(107,digest)
        self.assertEqual(source['observed_fields'],dict(cascade_index=117))
        step=dict(sid='2',psid='1',st=4,nst=1,cs=.01,ml=10,bl=2,
                  rl=[1],fstc={'4':1},cascade_index=1)
        raw=codec.encode(step,'Spin')
        self.assertEqual(codec.response(raw)['si']['cascade_index'],1)
        for other in (load(108,digest)[0],load(107,'0'*64)[0]):
            with self.assertRaisesRegex(ValueError,'117'):
                other.response(raw)
        for bad in (dict(cascade_index=None),dict(cascade_index=2),dict(st=1)):
            with self.assertRaises(ValueError):
                codec.response(codec.encode(dict(step,**bad),'Spin'))
        with self.assertRaises(ValueError):
            codec.response(raw+bytes([0xa8,7,1]))


class QueenReentryTests(unittest.TestCase):
    def test_last_free_spin_cascades_before_settlement(self):
        from fp_protocol_evidence import _advance_queen_free as advance
        a=dict(sid='10',psid='1',st=21,nst=21,fs=dict(s=1,ts=20,aw=10,ft=0),aw=12,
               bl=100,cs=.01,ml=10,tb=0,tbb=0)
        a['fs']['as']=0
        b=dict(a,sid='11',nst=22,fs=dict(a['fs'],s=0,aw=12),aw=14,
               blb=100,blab=100,bl=102,tw=2,np=2)
        c=dict(b,sid='12',st=22,nst=1,blb=102,blab=102,tw=0,np=0)
        self.assertEqual(advance(a,b),0)
        self.assertEqual(advance(b,c),0)
        for bad in (dict(bl=101),dict(psid='99'),dict(tb=1),dict(st=21),
                    dict(fs=dict(c['fs'],s=1)),dict(fs=dict(c['fs'],ft=1)),dict(fs=dict(c['fs'],aw=15))):
            with self.assertRaises(ValueError):
                advance(b,dict(c,**bad))


class ReentryRewardTests(unittest.TestCase):
    def test_queen_choice_is_only_an_open_reward(self):
        from pg_settled_round import queen_choice_entry
        from fp_protocol_evidence import _advance_queen_free
        start=dict(sid='1',psid='1',st=1,nst=3,cs=.01,ml=10,rl=[1]*3+[4]*17,cbf=dict(sc=3,m=1),
                   blb=102,blab=100,bl=100,tb=2,tbb=2,tw=0,aw=0,np=-2)
        fs={'ft':0,'ts':20,'s':20,'aw':0,'as':0}
        pick=dict(start,sid='2',st=3,nst=21,blb=100,tb=0,tbb=0,np=0,fs=fs)
        self.assertTrue(queen_choice_entry([start,pick],ongoing=True))
        self.assertFalse(queen_choice_entry([start,pick]))
        spin=dict(pick,sid='3',st=21,fs=dict(fs,s=19))
        self.assertEqual(_advance_queen_free(pick,spin),19)
        for bad in (dict(rl=[]),dict(psid='9'),dict(bl=101),dict(fs=dict(fs,ft=1))):
            self.assertFalse(queen_choice_entry([start,dict(pick,**bad)],ongoing=True))
        with self.assertRaises(ValueError):
            _advance_queen_free(pick,dict(spin,fs=dict(fs,s=18)))

    def test_rejected_reward_preserves_previous_step(self):
        from fp_protocol_evidence import _track_reentry_reward
        origin='https://example.invalid'
        prefix=origin+'/game-api/queen-of-bounty/v2/'
        saved=dict(sid='1',psid='1')
        def row(i,path,doc):
            raw=json.dumps(doc).encode()
            return dict(id=i,fp_rule_entry_row=1,status=200,method='POST',url=prefix+path,
                        has_body=True,size=len(raw),mime='application/json',read=lambda:raw,sha=sha256(raw).hexdigest())
        info=row(2,'GameInfo/Get',dict(err=None,dt=dict(ls=dict(si=saved))))
        denied=row(3,'spin',dict(err=dict(cd=1034),dt=dict(si=dict(sid='2'))))
        report={}
        _track_reentry_reward([info],[denied],(origin,'queen-of-bounty','v2'),None,report)
        self.assertTrue(report['blocked'] and report['round_open'])
        self.assertIn('1034',report['issue'])
        self.assertEqual(report['open_response_sha256'],info['sha'])
        refused=row(4,'spin',dict(success=False,code=500,result=None))
        _track_reentry_reward([info],[refused],(origin,'queen-of-bounty','v2'),None,report)
        self.assertIn('500',report['issue'])
        self.assertEqual(report['open_response_sha256'],info['sha'])


    def setUp(self):
        self.first = dict(sid='100',psid='100',st=1,nst=2,tb=2,tbb=2,cs=.01,ml=10,
                          blb=102,blab=100,bl=100,tw=0,aw=0,np=-2,fs=dict(s=1,ts=3))
        self.last = dict(self.first,sid='101',st=2,nst=1,tb=0,tbb=0,blb=100,
                         bl=124.6,tw=24.6,aw=24.6,np=24.6,fs=dict(ts=3))

    def test_extra_steps_and_terminal(self):
        from fp_protocol_evidence import _advance_reentry_reward
        self.assertEqual(_advance_reentry_reward(self.first,self.last),0)
        for extra in (1,2,3):
            step = dict(self.first,sid='101',st=2,tb=0,tbb=0,blb=100,np=0,
                        fs={'s':extra,'ts':3+extra,'as':extra})
            self.assertEqual(_advance_reentry_reward(self.first,step),extra)

    def test_full_board_can_end_early_only_with_matching_evidence(self):
        from fp_protocol_evidence import _advance_reentry_reward as advance
        for state,key,board in [(3,'bns',dict(cc=15,rl=[12]*15)),
                                (4,'rs',dict(rl=[3]*25,sop=[0]*25,wpl=list(range(25))))]:
            first = dict(self.first,st=state,nst=state,**{key:dict(s=2,ts=6)})
            last = dict(self.last,st=state,ctw=24.6,ssaw=24.6,**board,**{key:dict(ts=6)})
            self.assertEqual(advance(first,last),0)
            for bad in (dict(rl=[-1]+last['rl'][1:]),dict(ctw=10),dict(ssaw=0),
                        {key:dict(ts=7)},dict(nst=state)):
                with self.assertRaises(ValueError):
                    advance(first,dict(last,**bad))
            partial = dict(last,rl=[-1]+last['rl'][1:])
            self.assertEqual(advance(dict(first,**{key:dict(s=1,ts=6)}),partial),0)

    def test_empty_lantern_intermediate(self):
        from fp_protocol_evidence import _advance_reentry_reward as advance
        first = dict(self.first,nst=3,bns=dict(s=2,ts=3))
        mid = dict(first,sid='101',st=3,tb=0,tbb=0,blb=100,np=0,rl=[-1]*15,bns=dict(s=1,ts=3))
        self.assertEqual(advance(first,mid),1)
        for bad in (dict(rl=[12]*15),dict(cc=1),dict(ctw=0),dict(ssaw=0)):
            with self.assertRaises((KeyError,ValueError)):
                advance(first,dict(mid,**bad))

    def test_reject_unrelated_or_inconsistent(self):
        from fp_protocol_evidence import _advance_reentry_reward
        for bad in (dict(psid='99'),dict(sid='100'),dict(st=3),dict(nst=2),dict(tb=2),
                    dict(bl=125),dict(aw=0),dict(np=0),dict(ml=5),dict(blb=101),
                    dict(fs=dict(ts=5)),dict(fs=dict(ts=3,s=True))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _advance_reentry_reward(self.first,dict(self.last,**bad))


class RabbitReentryTests(unittest.TestCase):
    def test_eight_steps_include_paid_start_and_omit_zero(self):
        from pg_settled_round import warm_free_counts
        game = ('fortune-rabbit','v4')
        first = dict(rl=[2]*12,st=1,nst=2,tb=2,tbb=2,tw=0,aw=0,blb=20,blab=18,bl=18,np=-2,fs=dict(ts=8,s=7))
        mid = dict(first,st=2,tb=0,tbb=0,tw=14,aw=14,blb=18,bl=32,np=14,fs=dict(ts=8,s=6,aw=14))
        last = dict(mid,nst=1,blb=32,blab=32,tw=0,np=0,fs=dict(ts=8,aw=14))
        for x,n in ((first,7),(mid,6),(last,0)):
            self.assertEqual(warm_free_counts(x,game),(8,n,0))
        for bad in [dict(nst=1),dict(st=1),dict(tb=2),dict(aw=13),dict(bl=31),
                    dict(fs=dict(ts=8,aw=14)),dict(fs=dict(ts=8,s=True,aw=14)),
                    dict(fs=dict(ts=9,s=6,aw=14)),dict(fs=dict(ts=8,s=6,aw=14,extra=1))]:
            self.assertIsNone(warm_free_counts(dict(mid,**bad),game))


class OutbreakReceiptTests(unittest.TestCase):
    def test_only_same_window_exact_payment_can_confirm_entry(self):
        import sqlite3
        from fp_settled_entry import terminal_witness
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / 'game/fp/.fp-pending/batch'
            folder.mkdir(parents=True)
            wallet = root / 'instance/wallet/tes-test-wallet.sqlite'
            wallet.parent.mkdir(parents=True)
            db = sqlite3.connect(wallet)
            try:
                db.executescript('''
                    CREATE TABLE wallets(game_id,player_name,window_id);
                    CREATE TABLE receipts(game_id,player_name,parent_bet_id,bet_id,bet_units,win_units,balance_after);
                    INSERT INTO wallets VALUES ('1635221','p','win');
                    INSERT INTO receipts VALUES ('1635221','p','101','101',20000,40000,120000);
                ''')
            finally:
                db.close()
            first = dict(sid='101',tb=2,tw=4,bl=12)
            last = dict(sid='102',tb=0,tw=0,bl=12)
            def check(step=first, window='win', batch='batch'):
                identity = dict(game_id='tes-1635221',window_id=window,batch_id=batch)
                return terminal_witness(folder,identity,[dict(id=10)],[step,last])
            self.assertEqual(check(),dict(game_info=10,wallet_receipts=1))
            self.assertIsNone(check(window='other'))
            self.assertIsNone(check(batch='other'))
            for change in [dict(sid='100'),dict(tb=3),dict(tw=5),dict(bl=13)]:
                self.assertIsNone(check(dict(first,**change)))
            import shutil
            numbered=root/'instance/wallet-sds_fp_demo_05'/wallet.name
            numbered.parent.mkdir()
            shutil.copyfile(wallet,numbered)
            self.assertIsNone(check())
            wallet.unlink()
            self.assertEqual(check(),dict(game_info=10,wallet_receipts=1))


class MissingEngineTests(unittest.TestCase):
    def test_verified_samples_can_continue_but_cannot_pass_conversion(self):
        from fp_rule_readiness import classify_model
        source = dict(unique_steps=56, closed_rounds=43)
        protocol = dict(observed_steps=56, paid_rounds=43)
        audit = dict(verified_steps=56, holdout_paid_steps=2, holdout_zero_steps=3)
        result = {}
        classify_model(result, 'missing-engine', audit, source, protocol)
        self.assertEqual(result['failure_code'], 'verified_payout_missing_generator')
        self.assertEqual(result['status'], 'needs_adapter')
        self.assertEqual(result['action'], 'needs_adapter')
        for changes, counts in [({'verified_steps':55}, {}), ({'holdout_paid_steps':0}, {}),
                                ({'holdout_zero_steps':None}, {}), ({}, {'paid_rounds':44}),
                                ({}, {'observed_steps':57})]:
            with self.subTest(changes=changes, counts=counts):
                result['failure_code'] = 'verified_payout_missing_generator'
                classify_model(result, 'missing-engine', {**audit, **changes}, source, {**protocol, **counts})
                self.assertNotIn('failure_code', result)
                self.assertEqual(result['status'], 'needs_adapter')


class MaintenanceTests(unittest.TestCase):
    def test_wait_only_after_matching_closed_round(self):
        from fp_live_revision import maintenance_wait
        from pathlib import Path
        import tempfile,json
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'game/fp/.fp-pending/b'
            config=Path(tmp)/'instance/worklist/维护等待结清.json'
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps(dict(windows={'w':'b'})),encoding='utf8')
            rule=dict(status='ready',action='ready')
            r=dict(window_id='w',batch_id='b',round_open=False,last_response_sha256='a'*64,rule_readiness=rule)
            got=maintenance_wait(folder,r)
            self.assertEqual(got['rule_readiness']['action'],'wait')
            self.assertEqual(got['before_maintenance'],rule)
            import time
            for deadline in [time.time()-1, 'invalid', False, None]:
                config.write_text(json.dumps(dict(windows={'w':'b'},expiresAt=deadline)),encoding='utf8')
                self.assertEqual(maintenance_wait(folder,r),r)
            config.write_text(json.dumps(dict(windows={'w':'b'},expiresAt=time.time()+600)),encoding='utf8')
            self.assertEqual(maintenance_wait(folder,r),got)
            for change in [dict(round_open=True),dict(round_open=None),dict(window_id='other'),dict(batch_id='other')]:
                self.assertEqual(maintenance_wait(folder,{**r,**change}),{**r,**change})


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.gid=2175036
        # 按真实流程读取测试目录的菜单计划，避免单元测试查询正在录制的工作台数据库。
        from functools import partial
        from fp_targeted_menu import apply_plan
        plans = patch('fp_targeted_menu.apply_plan', partial(apply_plan, directory=self.root))
        plans.start()
        self.addCleanup(plans.stop)
        self.protocol=ProtocolEvidence(self.root,dict(site='tes-2175036',brand='PG',externalId=str(self.gid)),
                                       'a'*32,'b'*32)
        self.index=0
        self.codec=None

    def row(self,path,body,kind='fetch',mime='application/json',method='POST',form=True):
        self.index+=1
        raw=body if isinstance(body,bytes) else json.dumps(body).encode()
        file=str(self.index)
        (self.root/file).write_bytes(raw)
        row=dict(id=self.index, url='https://game.test'+path, status=200, state='complete',type=kind,
                 method=method, mime=mime, body=file, size=len(raw), request_headers=[])
        self.protocol.navigate(row)
        self.protocol.response(row,raw,form)
        return row

    def start(self,binary=False,auth=True,info=True,opening=None):
        entry=f'/{self.gid}/index.html'
        script=f'/{self.gid}/assets/main/index.f1d47.js'
        self.row(entry,('<canvas></canvas><script src="'+script+'"></script>').encode(),'document','text/html','GET')
        main=(Path(__file__).resolve().parents[3]/'games/omgapi.cc/lucky-mischief/frontend'/script.lstrip('/'))
        row=self.row(script,main.read_bytes() if binary else b'window.ready=true','script','text/javascript','GET')
        if binary:
            asset=dict(path=script,file=row['body'],source_sha256=self.protocol.records[row['id']]['sha'],output_bytes=row['size'])
            self.codec,*_=capture_codec(self.root,dict(entry=dict(path=entry),assets=[asset]),self.gid,'v4',{True})
        if auth:
            self.authorize(self.gid)
        if info:
            self.game_row('GameInfo/Get',dict(cs=[1],ml=[1],ls=dict(si=opening or self.si(1,opening=True)),cc='USD'))

    def test_entry_error_is_scoped_to_latest_attempt(self):
        self.start(auth=False,info=False)
        path='/web-api/auth/session/v2/verifyOperatorPlayerSession'
        def report():
            nav,revision,inputs=self.protocol.inputs()
            return self.protocol.analyze(nav,revision,inputs,published_check=False)
        self.row(path,dict(dt=None,err=dict(cd=1200,msg='private detail')))
        failed=report()
        self.assertIn('1200',failed['issue'])
        self.assertNotIn('private',failed['issue'])
        self.assertFalse(failed['checks']['gameInfo'])
        self.authorize(self.gid)
        self.assertNotIn('1200',report()['issue'])
        self.row(path,dict(dt=None,err=dict(cd='1200')))
        self.assertNotIn('1200',report()['issue'])
        self.start(auth=False,info=False)
        self.assertNotIn('1200',report()['issue'])

    def test_published_revision_rechecks_same_navigation_in_fresh_worker(self):
        import fp_live_revision as live
        self.start()
        self.game_row('Spin', dict(si=self.si(2,win=2)))
        nav,revision,inputs=self.protocol.inputs()
        baseline=self.protocol.analyze(nav,revision,inputs,published_check=False)
        self.assertTrue(baseline['checks']['gameInfo'])
        from fp_adapter_snapshot import stage
        stamp=live.source_digest()
        marker=self.root/'release/verified-adapter-revision.txt'
        stage(Path(live.__file__).resolve().parents[1],marker,stamp)
        with patch.object(live,'MARKER',marker),patch.object(live,'_pinned',None):
            try:
                updated=live.recheck(self.protocol,stamp,nav,revision,inputs)
            finally:
                if live._pinned:
                    live._pinned.close()
        for field in ('source_sha256','entry_sha256','window_id','batch_id','checks','last_response_sha256'):
            self.assertEqual(updated[field],baseline[field],field)

    def authorize(self,gid):
        self.row('/web-api/auth/session/v2/verifyOperatorPlayerSession',
                 dict(err=None,dt=dict(gm=[dict(gid=gid,st=1)],geu='game-api/test-game/')))

    def game_row(self,route,data):
        if self.codec:
            body=self.codec.reply(data,route=='GameInfo/Get',0)
            return self.row('/game-api/test-game/v4/'+route,body,mime='application/octet-stream')
        return self.row('/game-api/test-game/v4/'+route,dict(dt=data,err=None))

    @staticmethod
    def si(i,win=0,opening=False):
        stake=0 if opening else 1
        return dict(sid=str(i),psid=str(i),st=1,nst=1,cs=1,ml=1,rl=[2,1,2],blb=100,tb=stake,tw=win,
                    blab=100-stake,bl=100-stake+win)

    def snapshot(self):
        return self.protocol.analyze(*self.protocol.inputs())

    def test_warm_entry_requires_last_complete_paid_chain_in_same_window(self):
        identity=self.protocol.identity
        self.root=self.root/identity['batch_id']
        (self.root/'bodies').mkdir(parents=True)
        self.protocol.folder=self.root
        self.start()
        paid={**self.si(9),'nst':4}
        last={**self.si(10,win=3,opening=True),'psid':'9','st':4,'blb':99,'blab':99,'bl':102}
        self.game_row('Spin',dict(si=paid))
        self.game_row('Spin',dict(si=last))
        previous=[]
        for old in self.protocol.records.values():
            body='bodies/'+old['body']
            (self.root/body).write_bytes((self.root/old['body']).read_bytes())
            previous.append(dict(old,body=body,fp_rule_entry_row=self.protocol.navigation))
        header=dict(id=identity['batch_id'],fp_window_id=identity['window_id'],target_game=self.protocol.target)
        def journal(current,rows):
            (self.root/'requests.journal').write_text(''.join(json.dumps(row)+'\n' for row in [current,*rows]),encoding='utf-8')
        journal(header,previous)
        self.start(opening=last)
        def recheck():
            self.protocol.profile_key=None
            return self.protocol.analyze(*self.protocol.inputs(),published_check=False)
        report=recheck()
        self.assertTrue(report['checks']['gameInfo'])
        self.assertEqual(report['warm_entry_round']['steps'],2)
        self.assertEqual(report['observed_steps'],0)
        self.assertFalse(report['checks']['paidRounds'])
        lower_route = [dict(r,url=r['url'].removesuffix('/Spin')+'/spin')
                       if r['url'].endswith('/Spin') else r for r in previous]
        journal(header,lower_route)
        self.assertEqual(recheck()['warm_entry_round']['steps'],2)
        for label, head, rows in [
            ('同局路径改变',header,lower_route[:-1]+previous[-1:]),
            ('其他窗',dict(header,fp_window_id='other'),previous),
            ('缺少付费起点',header,previous[:-2]+previous[-1:]),
            ('结算响应未写全',header,previous+[dict(previous[-1],state='pending')]),
            ('版本不同',header,[dict(previous[0],body=previous[1]['body']),*previous[1:]]),
            ('其他 API',header,previous[:-1]+[dict(previous[-1],url='https://other.test/game-api/test-game/v4/Spin')]),
        ]:
            with self.subTest(label=label):
                journal(head,rows)
                self.assertFalse(recheck()['checks']['gameInfo'])
        journal(header,previous)
        for state in (dict(last,rl=[2,2,2]),dict(last,nst=4),dict(last,psid='another'),dict(last,bl=999)):
            with self.subTest(state=state):
                self.start(opening=state)
                self.assertFalse(recheck()['checks']['gameInfo'])

    def test_warm_binary_bonus_tracks_settlement_without_counting_reopened_round(self):
        from fp_settled_entry import warm_free_counts
        for game,size,start in [('genies-3-wishes',15,3),('wild-bandito',25,22)]:
            route=('https://game.test',game,'v4')
            common=dict(self.si(3,opening=True),sid='3',psid='1',rl=[2]*size,tbb=0)
            saved=dict(common,st=start,nst=21,fs={'s':1,'ts':8})
            last=dict(common,sid='4',st=21,nst=1,tw=3,bl=103,fs={'ts':8,'aw':3})
            info={'status':200,'id':8,'sha':'a'*64,'url':route[0]+'/game-api/'+game+'/v4/GameInfo/Get',
                  '_pg_dt':{'ls':{'si':saved}}}
            raw={'status':200,'id':9,'sha':'b'*64,'mime':'application/octet-stream','size':25,'read':lambda:b''}
            for changed,ok in [(last,True),(dict(last,fs={'ts':8,'s':1,'aw':3}),False),
                               (dict(last,fs={'ts':8,'aw':7}),False),(dict(last,psid='9'),False),
                               (dict(last,tb=1),False),(dict(last,blb=90),False)]:
                with self.subTest(game=game,changed=changed):
                    codec=SimpleNamespace(response=lambda _, opening:{'si':changed})
                    report=dict(last_response_sha256=raw['sha'])
                    ProtocolEvidence._resumed_free_round([info],[raw],route,codec,report)
                    self.assertEqual(report.get('settled_reward_sha256')==raw['sha'],ok)
                    self.assertEqual(report.get('round_open'),not ok)
            self.assertIsNone(warm_free_counts(saved,('test-game','v4')))

    def test_model_gap_cannot_hide_new_unanswered_or_failed_spin(self):
        self.start()
        old = {'rule_readiness': {'status':'needs_adapter','action':'needs_adapter','entry_row':self.protocol.navigation,
                                  'failure_code':'unmatched_grouped_ways'}}
        row = dict(id=1000,url='https://game.test/game-api/test-game/v4/Spin',type='fetch',method='POST')
        self.protocol.navigate(row)
        self.assertEqual(self.protocol.latest_rules(old)['action'],'wait')
        self.protocol.finished(row,False)
        self.assertEqual(self.protocol.latest_rules(old)['action'],'review')

    def test_saved_menu_proof_stays_visible_while_matching_assets_arrive(self):
        self.start()
        data=b'{"ready":true}'
        path=f'/{self.gid}/help.json'
        self.protocol.saved_panels.expected={('https://game.test',path):{sha256(data).hexdigest()}}
        stamp=self.protocol.last_static_change
        self.row(path,data,method='GET')
        self.row(f'/{self.gid}/image.png',b'picture',method='GET')
        self.assertEqual(stamp,self.protocol.last_static_change)
        self.row(path,b'{"changed":true}',method='GET')
        self.assertGreater(self.protocol.last_static_change,stamp)

    def test_inline_warm_navigation_reports_missing_gameinfo_after_verifying_cached_main(self):
        self.row(f'/{self.gid}/index.html',b'<canvas></canvas><script>window.boot()</script>',
                 'document','text/html','GET')
        script=b'window.boot=function(){}'
        (self.root/'main.js').write_bytes(script)
        asset=dict(file='main.js',output_bytes=len(script),source_sha256=sha256(script).hexdigest())
        for actual,expected in [(script,True),(b'X'*len(script),False)]:
            with self.subTest(verified=expected):
                (self.root/'main.js').write_bytes(actual)
                self.protocol.profile_key=None
                with patch.object(self.protocol.saved_panels,'control_script',return_value=(self.root,asset)):
                    result=self.protocol.analyze(*self.protocol.inputs(),published_check=False)
                self.assertEqual(result['checks']['startup'],expected)
                self.assertFalse(result['checks']['gameInfo'])

    def test_cached_main_decodes_only_matching_warm_navigation_free_step(self):
        self.start(binary=True)
        self.row('/shared/loader.js',b'loader-v1','script','text/javascript','GET')
        prior=self.protocol
        entry=prior.records[prior.navigation]
        old=[dict(r) for r in prior.records.values() if r['method']=='GET']
        main=next(r for r in old if '/assets/main/' in r['url'])
        body=(self.root/main['body']).read_bytes()
        (self.root/'bodies').mkdir()
        main['body']='bodies/'+main['sha']+'.js'
        (self.root/main['body']).write_bytes(body)
        for loader,matched in ((b'loader-v1',True),(b'loader-v2',False)):
            with self.subTest(matched=matched):
                self.protocol=ProtocolEvidence(self.root,prior.target,'c'*32,'d'*32)
                self.protocol.saved_panels.previous.append((self.root,entry,old,{},{}))
                self.row(f'/{self.gid}/index.html',(self.root/entry['body']).read_bytes(),'document','text/html','GET')
                self.row('/shared/loader.js',loader,'script','text/javascript','GET')
                self.authorize(self.gid)
                self.game_row('GameInfo/Get',dict(cs=[1],ml=[1],ls=dict(si=self.si(1,opening=True)),cc='USD'))
                free=self.game_row('Spin',dict(si={**self.si(3,opening=True),'st':4,'psid':'2'}))
                free['fp_rule_entry_row']=self.protocol.navigation
                report=self.snapshot()
                self.assertFalse(report['checks']['startup'])
                self.assertFalse(report['checks']['gameInfo'])
                raw=(self.root/free['body']).read_bytes()
                state=self.protocol.decoded_binary_reply(free,raw,sha256(raw).hexdigest(),False)
                if matched:
                    self.assertEqual((state['dt']['si']['tb'],state['dt']['si']['nst']),(0,1))
                else:
                    self.assertIsNone(state)

    def test_warm_navigation_rule_manifest_uses_the_script_that_decoded_its_gameinfo(self):
        self.start(binary=True)
        script=next(r for r in self.protocol.records.values() if '/assets/main/' in r['url'])
        body=(self.root/script['body']).read_bytes()
        main=f'/{self.gid}/assets/main/index.f1d47.js'
        entry=f'/{self.gid}/index.html'
        html=b'<canvas></canvas><script src="/shared/loader.js"></script>'
        for index,loader in enumerate((b'loader-v1',b'loader-v1',b'loader-v2')):
            self.row(entry,html,'document','text/html','GET')
            self.row('/shared/loader.js',loader,'script','text/javascript','GET')
            if index==0:
                self.row(main,body,'script','text/javascript','GET')
            self.authorize(self.gid)
            self.game_row('GameInfo/Get',dict(cs=[1],ml=[1],ls=dict(si=self.si(1,opening=True)),cc='USD'))
            report=self.snapshot()
            if index<2:
                self.assertTrue(report['checks']['gameInfo'])
                manifest=self.protocol.rule_manifest
                self.assertEqual([a['source_sha256'] for a in manifest['assets'] if a['path']==main],[sha256(body).hexdigest()])
            else:
                self.assertFalse(report['checks']['gameInfo'])
                self.assertIsNone(self.protocol.rule_manifest)

    def test_new_window_with_dynamic_loader_can_use_unique_archived_main(self):
        self.start(binary=True)
        main=next(dict(r) for r in self.protocol.records.values() if '/assets/main/' in r['url'])
        archive=self.root/'archive'
        (archive/'bodies').mkdir(parents=True)
        body=(self.root/main['body']).read_bytes()
        main['body']='bodies/'+main['sha']+'.js'
        (archive/main['body']).write_bytes(body)
        html=b'<canvas></canvas><script src="/shared/loader.js"></script>'
        path=f'/{self.gid}/index.html'
        row=self.row(path,html,'document','text/html','GET')
        old=self.protocol.records[row['id']]
        row=self.row('/shared/loader.js',b'loader-v1','script','text/javascript','GET')
        loader=self.protocol.records[row['id']]
        for content,expected in ((b'loader-v1',True),(b'loader-v2',False)):
            self.protocol=ProtocolEvidence(self.root,self.protocol.target,'c'*32,'d'*32)
            self.protocol.saved_panels.previous.append((archive,old,[old,loader,main],{},{}))
            self.row(path,html,'document','text/html','GET')
            self.row('/shared/loader.js',content,'script','text/javascript','GET')
            self.authorize(self.gid)
            self.game_row('GameInfo/Get',dict(cs=[1],ml=[1],ls=dict(si=self.si(1,opening=True)),cc='USD'))
            report=self.snapshot()
            self.assertEqual(report['checks']['gameInfo'],expected)
            if expected:
                assets=self.protocol.rule_manifest['assets']
                self.assertEqual([a['file'] for a in assets if a['source_sha256']==main['sha']],[str(archive/main['body'])])

    def test_fortune_gods_resumed_round_must_close_before_entry_reload(self):
        self.protocol=ProtocolEvidence(self.root,dict(site='tes-3',brand='PG',externalId='3'),'a'*32,'b'*32)
        self.row('/3/index.html',b'<canvas></canvas><script src="/3/boot.js"></script>','document','text/html','GET')
        self.row('/3/boot.js',b'window.ready=true','script','text/javascript','GET')
        self.row('/web-api/auth/session/v2/verifyOperatorPlayerSession',dict(err=None,dt=dict(gm=[dict(gid=3,st=1)],geu='game-api/fortune-gods/')))
        prefix='/game-api/fortune-gods/v2/'
        def add_info(si):
            self.row(prefix+'GameInfo/Get',dict(err=None,dt=dict(cs=[1],ml=[1],ls=dict(si=si),cc='USD')))
        opening={**self.si(41),'nst':4,'tbb':1,'rs':{'ir':True}}
        add_info(opening)
        self.assertTrue(self.snapshot()['round_open'])
        end={**self.si(42,opening=True),'psid':'41','st':4,'nst':1,'tbb':0,'rs':{'ir':False}}
        self.row(prefix+'spin',dict(err=None,dt=dict(si={**end,'psid':'99'})))
        self.assertTrue(self.snapshot()['round_open'])
        self.row(prefix+'GameInfo/Get',dict(err=None,dt=dict(cs=[1],ml=[1],ls=dict(si=opening),cc='USD')))
        self.row(prefix+'spin',dict(err=None,dt=dict(si=end)))
        proof=self.snapshot()
        self.assertIs(proof['round_open'],False)
        self.assertFalse(proof['checks']['gameInfo'])
        self.assertEqual(proof['paid_rounds'],0)
        add_info(end)
        self.assertTrue(self.snapshot()['checks']['gameInfo'])

    def test_jurassic_packed_reward_reentry_requires_same_round_and_counter(self):
        self.protocol=ProtocolEvidence(self.root,dict(site='tes-110',brand='PG',externalId='110'),'a'*32,'b'*32)
        script='/110/assets/main/index.test.js'
        prefix='/game-api/jurassic-kingdom/v4/'
        def declaration(name, fields):
            entries = ''.join("__decorate([p['api']('%s',%d,'%s',%s,!0x1,!0x1)],g['prototype']);" %
                              (key, tag, kind, '!0x0' if repeated else '!0x1') for key,tag,kind,repeated in fields)
            return "'%s':[function(){%s__decorate([p['messageName']('%s')],g)},{}]" % (name,entries,name)
        script_body=','.join((declaration('GeneralSlotTransactionModel',[
            ('ml',51,'uint32',False),('cs',52,'double',False),('rl',53,'uint32',True)]),
            declaration('SlotCommonResponse',[('fs',115,'TestFree',False)]),
            declaration('GeneralSlotSystemModel',[('cs',20,'double',True),('ml',21,'uint32',True)]),
            declaration('TestFree',[('s',1,'uint32',False),('ts',2,'uint32',False),('as',3,'uint32',False)]))).encode()
        def enter(auth=110):
            self.row('/110/index.html',('<canvas></canvas><script src="'+script+'"></script>').encode(),'document','text/html','GET')
            main=self.row(script,script_body,'script','text/javascript','GET')
            assets=[dict(path=script,file=main['body'],source_sha256=sha256(script_body).hexdigest(),output_bytes=len(script_body))]
            self.codec,*_=capture_codec(self.root,dict(entry=dict(path='/110/index.html'),assets=assets),110,'v4',{False})
            self.row('/web-api/auth/session/v2/verifyOperatorPlayerSession',dict(err=None,dt=dict(gm=[dict(gid=auth,st=1)],geu='game-api/jurassic-kingdom/')))
        def add(si, info=False, coins=None):
            data=dict(cs=coins or [1],ml=[1],ls=dict(si=si),cc='USD') if info else dict(si=si)
            return self.row(prefix+('GameInfo/Get' if info else 'Spin'),self.codec.reply(data,info,0),
                            mime='application/octet-stream',form=False)
        opening=dict(self.si(41,opening=True),st=21,nst=21,psid='39',fs={'s':1,'ts':13})
        falling=dict(opening,sid='42',nst=22,fs={'ts':13})
        end=dict(falling,sid='43',st=22,nst=1)
        enter()
        add(opening,True)
        self.assertIs(self.snapshot()['round_open'],True)
        add(falling)
        report=self.snapshot()
        self.assertTrue(report['round_open'])
        self.assertFalse(report['checks']['gameInfo'])
        self.assertFalse(report['blocked'])
        self.assertEqual(report['rule_readiness']['action'],'wait')
        add(falling)
        self.assertIs(self.snapshot()['round_open'],True)
        last=add(end)
        report=self.snapshot()
        self.assertFalse(report['round_open'])
        self.assertFalse(report['checks']['gameInfo'])
        self.assertEqual((report['paid_rounds'],report['observed_steps']),(0,0))
        self.assertEqual(report['rule_readiness']['action'],'reload_entry')
        self.assertEqual(report['settled_reward_sha256'],self.protocol.records[last['id']]['sha'])
        add(self.si(44))
        self.assertNotIn('settled_reward_sha256',self.snapshot())
        for st in (21,22):
            enter()
            add(dict(end,st=st),True)
            self.assertTrue(self.snapshot()['checks']['gameInfo'])
        for invalid in (dict(falling,psid='99'),dict(falling,fs={'s':1,'ts':13}),dict(falling,tb=1),
                        dict(falling,tbb=1),dict(falling,ml=2),dict(falling,sid='41')):
            enter()
            add(opening,True)
            add(invalid)
            report=self.snapshot()
            self.assertTrue(report['blocked'])
            self.assertIsNot(report['round_open'],False)
            self.assertFalse(report['checks']['gameInfo'])
        enter()
        add(opening,True)
        add(opening,True,coins=[2])
        report=self.snapshot()
        self.assertIsNone(report['round_open'])
        self.assertFalse(report['checks']['gameInfo'])
        self.assertIn('启动配置不一致',report['issue'])
        enter(auth=111)
        add(opening,True)
        self.assertIsNone(self.snapshot()['round_open'])

    def test_mask_carnival_resumes_only_its_matching_free_chain(self):
        target=dict(site='tes-118',brand='PG',externalId='118')
        prefix='/game-api/mask-carnival/v2/'
        def enter(gid=118):
            self.protocol=ProtocolEvidence(self.root,target,'a'*32,'b'*32)
            self.row('/118/index.html',b'<canvas></canvas><script src="/118/start.js"></script>','document','text/html','GET')
            self.row('/118/start.js',b'window.ready=true','script','text/javascript','GET')
            self.row('/web-api/auth/session/v2/verifyOperatorPlayerSession',
                     dict(err=None,dt=dict(gm=[dict(gid=gid,st=1)],geu='game-api/mask-carnival/')))
        def add(step,info=False):
            data=dict(cs=[1],ml=[1],ls=dict(si=step),cc='USD') if info else dict(si=step)
            return self.row(prefix+('GameInfo/Get' if info else 'Spin'),dict(dt=data,err=None))
        def free(remaining,total=10,extra=0,award=4):
            return dict(cmbv=0,s=remaining,pmbv=0,aw=award,lwa=0,twbm=0,nosa=extra,ts=total)

        opening=dict(self.si(41,opening=True),psid='37',tbb=0,st=22,nst=21,rl=[2]*20,fs=free(1))
        retrigger=dict(opening,sid='42',st=21,nst=21,fs=free(1,11,1))
        cascade=dict(opening,sid='43',st=21,nst=22,fs=free(0,11,award=6),tw=2,bl=102)
        closed=dict(opening,sid='44',st=22,nst=1,fs=free(0,11,award=6),blb=102,blab=102,bl=102)
        enter()
        add(opening,True)
        self.assertIs(self.snapshot()['round_open'],True)
        for step in (retrigger,retrigger,cascade):
            add(step)
            self.assertIs(self.snapshot()['round_open'],True)
        last=add(closed)
        result=self.snapshot()
        self.assertIs(result['round_open'],False)
        self.assertFalse(result['checks']['gameInfo'])
        self.assertEqual((result['observed_steps'],result['paid_rounds']),(0,0))
        self.assertEqual(result['settled_reward_sha256'],self.protocol.records[last['id']]['sha'])
        for changed in (dict(psid='38'),dict(sid='41'),dict(fs=free(0)),dict(tb=1),dict(cs=2),
                        dict(blb=103,blab=103,bl=103),dict(fs=free(1,11,1,award=12))):
            with self.subTest(changed=changed):
                enter()
                add(opening,True)
                add(dict(retrigger,**changed))
                report=self.snapshot()
                self.assertTrue(report['blocked'])
                self.assertNotIn('settled_reward_sha256',report)
        enter()
        add(closed,True)
        self.assertTrue(self.snapshot()['checks']['gameInfo'])
        for bad in (dict(fs=free(1)),dict(fs=free(0,10,1)),dict(tbb=1),dict(bl=0)):
            with self.subTest(bad=bad):
                enter()
                add(dict(closed,**bad),True)
                self.assertFalse(self.snapshot()['checks']['gameInfo'])
        enter(gid=119)
        add(closed,True)
        self.assertFalse(self.snapshot()['checks']['gameInfo'])

    def test_candy_free_extension_keeps_controls_and_reports_conversion_gap(self):
        from copy import deepcopy
        from pg_codec import Codec, transport
        self.start(binary=True)
        row=self.game_row('Spin',dict(si=self.si(3,opening=True)))
        raw=(self.root/row['body']).read_bytes()
        types=deepcopy(self.codec.types)
        types['Spin']['fields']['fs']={'id':115,'type':'CandySuperwinFreeSpin'}
        types['CandySuperwinFreeSpin']={'fields':{'s':{'id':1,'type':'uint32'}}}
        codec=Codec(100,types,'form-protobuf')
        extra=transport.field(115,2,transport.field(6,2,b'abc'))
        self.assertEqual(codec.control_state(raw+extra),codec.control_state(raw))
        self.assertEqual(ProtocolEvidence._step(dict(row,read=lambda:raw+extra),codec),
                         '原版声明未覆盖 CandySuperwinFreeSpin 字段 6')
        for invalid in (extra+extra,transport.field(115,2,b'\x32\x04a'),
                        transport.field(115,2,transport.field(1,2,b'x')),
                        transport.field(115,2,transport.field(7,2,b'x'))):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                codec.control_state(raw+invalid)

    def test_current_binary_response_can_drive_free_step_but_not_count_a_paid_spin(self):
        from fp_spin_driver import PendingInput, PgTraffic, SpinDriver
        class Frame:
            pass
        frame=Frame()
        self.start(binary=True)
        free=self.game_row('Spin',dict(si={**self.si(3,win=2,opening=True),'st':4,'psid':'2'}))
        free['fp_rule_entry_row']=self.protocol.navigation
        raw=(self.root/free['body']).read_bytes()
        self.snapshot()
        req=type('Request',(),{'frame':frame})()
        async def body():
            return raw
        response=SimpleNamespace(request=req,headers={'content-type':'application/octet-stream'},body=body)
        cap=SimpleNamespace(requests={req:free},protocol=self.protocol,accepting=True,protocol_job=None)
        driver=SpinDriver(None,'',None)
        traffic=driver.pg_traffic[frame]=PgTraffic(spins=2)
        watch=PendingInput(frame,'t',traffic,1,1,0,1,'a')
        with patch.dict(capture_runtime.SESSIONS,{'x':cap}):
            asyncio.run(driver.spin_response(response,watch,traffic,2))
        self.assertEqual(watch.free_step,'3')
        self.assertEqual(traffic.last_cash_step,('2','3',102))
        tail=dict(self.si(4,opening=True),st=4,psid='2',blb=102,blab=102,bl=102)
        encoded_tail=self.codec.reply(dict(si=tail),False,0)
        traffic.note_state(self.codec.control_state(encoded_tail)['si'],None)
        self.assertEqual(traffic.last_cash_step,('2','3',102))
        bad_tail=self.codec.reply(dict(si=dict(tail,bl=103)),False,0)
        with self.assertRaisesRegex(ValueError,'金额与钱包余额不一致'):
            self.codec.control_state(bad_tail)
        self.assertFalse(traffic.round_open)
        self.assertEqual(traffic.response_sha,sha256(raw).hexdigest())
        from pg_codec import transport
        with_extra=raw+transport.field(894,2,b'unknown')
        with self.assertRaisesRegex(ValueError,'未覆盖'):
            self.codec.response(with_extra)
        self.assertEqual(self.codec.control_state(with_extra)['si']['tb'],0)
        with self.assertRaisesRegex(ValueError,'未覆盖'):
            self.codec.control_state(raw+transport.field(99,0,1))
        with self.assertRaises(ValueError):
            self.codec.control_state(with_extra[:-1])
        err=transport.field(1,2,b'1034')+transport.field(2,2,b'Invalid request')+transport.field(4,0,3)
        rejected=raw+transport.field(999,2,err)
        row=self.row('/game-api/test-game/v4/Spin',rejected,mime='application/octet-stream')
        row['fp_rule_entry_row']=self.protocol.navigation
        self.assertEqual(self.protocol.decoded_binary_reply(row,rejected,sha256(rejected).hexdigest(),False),
                         {'dt':{'si':{'sid':'3'}},'err':{'cd':'1034','msg':'Invalid request'}})
        self.assertIsNone(self.protocol.decoded_binary_reply(free,raw,'0'*64,False))
        self.assertIsNone(self.protocol.decoded_binary_reply(free,raw,sha256(raw).hexdigest(),True))
        self.protocol.reset_navigation()
        self.assertIsNone(self.protocol.decoded_binary_reply(free,raw,sha256(raw).hexdigest(),False))

    def test_json_boundary_duplicates_wallet_and_navigation(self):
        self.start()
        for i in range(2,10):
            self.game_row('Spin',dict(si=self.si(i,win=5 if i==2 else 0)))
        base=self.snapshot()
        self.assertEqual((base['paid_rounds'],base['observed_steps']),(8,8))
        self.assertEqual((base['winning_rounds'],base['losing_rounds']),(1,7))
        self.assertEqual((base['holdout_paid_steps'],base['holdout_zero_steps']),(0,7))
        self.assertFalse(base['checks']['winning'])  # 唯一赢步在建模首局，不能作为独立留出样本。
        self.game_row('Spin',dict(si=self.si(9)))
        self.game_row('Spin',dict(si=self.si(10,win=5)))
        good=self.snapshot()
        self.assertTrue(all(good['checks'].values()))
        self.assertEqual((good['round_open'],good['paid_rounds']),(False,9))
        self.game_row('Spin',dict(si={**self.si(11),'nst':4}))
        self.assertTrue(self.snapshot()['round_open'])
        self.game_row('Spin',dict(si={**self.si(12,opening=True),'psid':'11','st':4}))
        self.assertTrue(self.snapshot()['checks']['wallet'])
        self.game_row('Spin',dict(si={**self.si(13),'bl':17}))
        self.assertFalse(self.snapshot()['checks']['wallet'])
        self.game_row('Spin',dict(si=self.si(13)))
        self.assertTrue(self.snapshot()['blocked'])
        self.start(auth=False)
        self.authorize(8)
        wrong=self.snapshot()
        self.assertFalse(wrong['checks']['gameInfo'])
        self.assertEqual(wrong['observed_steps'],0)

    def test_decisions_preserve_unknown_body_and_route_missing_material(self):
        self.start(info=False)
        self.assertEqual(self.snapshot()['rule_readiness']['action'],'reload_entry')
        self.game_row('GameInfo/Get',dict(cs=[1],ml=[1],ls=dict(si=self.si(1,opening=True)),cc='USD'))
        missing=self.snapshot()['rule_readiness']
        self.assertEqual((missing['action'],set(missing['panels'])),('open_panels',{'rules','paytable'}))
        spin=self.game_row('Spin',dict(si={**self.si(2),'nmk':{'unmapped':3}}))
        proof=self.snapshot()['rule_readiness']
        self.assertEqual(proof['action'],'needs_adapter')
        self.assertIn('nmk',proof['reason'])
        self.assertTrue((self.root/spin['body']).is_file())

    def test_binary_using_same_game_script_then_undecodable_body(self):
        self.start(binary=True)
        for i in range(2,10):
            self.game_row('Spin',dict(si=self.si(i,win=2 if i%2 else 0)))
        self.assertTrue(all(self.snapshot()['checks'].values()))
        self.row('/game-api/test-game/v4/Spin',b'bad',mime='application/octet-stream')
        bad=self.snapshot()
        self.assertTrue(bad['blocked'])
        self.assertFalse(bad['checks']['wallet'])
        self.assertIsNone(bad['round_open'])
        self.assertIsNone(bad['holdout_paid_steps'])
        self.assertIsNone(bad['winning_rounds'])

    def test_bound_unsupported_info_reports_adapter_and_only_a_successful_same_route_receipt(self):
        opening={**self.si(1,opening=True),'acw':0.0}
        self.start(opening=opening)
        row=self.game_row('Spin',dict(si=self.si(2)))
        self.row('/game-api/another-game/v4/Spin',dict(err=None,dt=dict(si=self.si(3))))
        self.row('/game-api/test-game/v3/Spin',dict(err=None,dt=dict(si=self.si(4))))
        with patch.object(self.protocol.saved_panels,'resolve',return_value=([],{'rules':{'kind':'rules'}},None)):
            real=self.snapshot()
        self.assertEqual(real['reused_panels'],{'rules':{'kind':'rules'}})
        self.assertEqual(real['rule_readiness']['status'],'needs_adapter')
        self.assertIn('GameInfo 未通过核对',real['issue'])
        self.assertIn('acw',real['rule_readiness']['reason'])
        self.assertTrue(real['blocked'])
        self.assertFalse(real['checks']['gameInfo'])
        self.assertIsNone(real['round_open'])
        self.assertEqual(real['observed_steps'],0)
        self.assertEqual(real['last_spin_row'],row['id'])
        self.assertEqual(real['last_response_sha256'],self.protocol.records[row['id']]['sha'])
        self.row('/game-api/test-game/v4/Spin',dict(err=dict(cd=1302),dt=dict(si=self.si(2))))
        rejected=self.snapshot()
        self.assertIsNone(rejected['last_response_sha256'])
        self.assertNotIn('last_spin_row',rejected)

        self.start(auth=False,opening=opening)
        self.authorize(999)
        self.game_row('Spin',dict(si=self.si(2)))
        mismatch=self.snapshot()
        self.assertEqual(mismatch['rule_readiness']['status'],'needs_capture')
        self.assertIn('会话验证',mismatch['issue'])
        self.assertNotIn('acw',mismatch['issue'])
        self.assertIsNone(mismatch['last_response_sha256'])
        self.start(info=False)
        self.game_row('Spin',dict(si=self.si(2)))
        missing=self.snapshot()
        self.assertIn('唯一 GameInfo/Get',missing['issue'])
        self.assertEqual(missing['rule_readiness']['status'],'needs_capture')
        self.assertIsNone(missing['last_response_sha256'])

    def test_multistep_payout_belongs_to_one_closed_round(self):
        self.start()
        self.assertIsNone(self.snapshot()['winning_rounds'])
        self.game_row('Spin',dict(si=self.si(2)))
        self.game_row('Spin',dict(si={**self.si(3,win=4),'nst':4}))
        open_round=self.snapshot()
        self.assertEqual((open_round['winning_rounds'],open_round['losing_rounds']),(0,1))
        self.assertRegex(open_round['open_step_sha256'],'^[a-f0-9]{64}$')
        self.assertEqual(open_round['open_response_sha256'],self.protocol.records[self.index]['sha'])
        self.row('/new-resource.css',b'.foo{display:block}','stylesheet','text/css','GET')
        self.assertEqual(self.snapshot()['open_step_sha256'],open_round['open_step_sha256'])
        self.game_row('Spin',dict(si={**self.si(4,win=8,opening=True),'psid':'3','st':4,'nst':4}))
        self.assertNotEqual(self.snapshot()['open_step_sha256'],open_round['open_step_sha256'])
        self.game_row('Spin',dict(si={**self.si(5,opening=True),'psid':'3','st':4}))
        self.game_row('Spin',dict(si={**self.si(5,opening=True),'psid':'3','st':4}))
        closed=self.snapshot()
        self.assertIsNone(closed['open_step_sha256'])
        self.assertIsNone(closed['open_response_sha256'])
        self.assertEqual((closed['winning_rounds'],closed['losing_rounds']),(1,1))
        self.assertEqual((closed['holdout_paid_steps'],closed['holdout_zero_steps']),(2,1))

    def test_generic_six_require_game_specific_rules_and_training_branches(self):
        self.start()
        def spin(i):
            return self.game_row('Spin',dict(si=dict(self.si(i,win=i%2),bf=None,lf=None,ldf=None,rwsp=None,wp=None)))
        for i in range(2,13): spin(i)
        base=self.snapshot()
        self.assertTrue(all(base['checks'].values()))
        self.assertIn('赔付表',base['rule_readiness']['reason'])
        root=f'/{self.gid}/'
        self.row(root+'paytable.json',{'data':[{'segment_content':[{'id':'symbol_payout_table',
            'content':[{'value':{'table':[{'3':5}]}}]}]}]},method='GET')
        self.row(root+'rules.json',{'GameRules':{'features':'Ball Feature, Lion Dance Feature on reels 2 and 4; either 2 or 5 times; either 5 or 10 times.'}},method='GET')
        report=self.snapshot()
        result=report['rule_readiness']
        self.assertTrue(all(report['checks'].values()))
        self.assertEqual((result['status'],result['family'],result['checked_rounds'],result['checked_steps']),
                         ('needs_capture','fixed-lines-paired-reel-bonus',11,11))
        self.assertTrue(any('双球选奖' in s for s in result['gaps']))
        self.assertEqual(len(result['rule_sources']),2)
        self.assertEqual(result['through_spin_row'],report['last_spin_row'])
        self.assertEqual(report['last_response_sha256'],self.protocol.records[report['last_spin_row']]['sha'])
        with patch('fp_rule_readiness.compile_rules',side_effect=AssertionError('相同原件不能重复编译')):
            self.assertEqual(self.snapshot()['rule_readiness'],result)
            spin(13)
            self.protocol.rule_check.next_check=float('inf')
            pending=self.protocol.analyze(*self.protocol.inputs(),force=False)['rule_readiness']
            self.assertEqual((pending['status'],pending['current']),('checking',False))
        final=self.snapshot()['rule_readiness']
        self.assertEqual(final['through_spin_row'],self.index)
        self.assertNotEqual(final['source_sha256'],result['source_sha256'])
        # 重载后的同款窗口不能使用前一次打开的规则与赔付表冒充本次材料。
        self.start()
        for i in range(20,30): spin(i)
        self.assertFalse(self.snapshot()['rule_readiness']['rule_sources'])

    def test_pending_spin_and_failed_latest_reply_invalidate_previous_ready(self):
        self.start()
        source={'rule_readiness':{'status':'ready','current':True}}
        item=dict(id=self.index+1,url='https://game.test/game-api/test-game/v4/Spin',method='POST',type='xhr')
        self.protocol.navigate(item)
        self.assertFalse(self.protocol.latest_rules(source)['current'])
        self.protocol.finished(item,False)
        self.assertEqual(self.protocol.latest_rules(source)['status'],'needs_capture')
        self.game_row('Spin',dict(si=self.si(2)))
        self.assertEqual(self.protocol.latest_rules(source)['status'],'ready')


class CandyBurstGeometryTests(unittest.TestCase):
    def test_groups_use_original_board_and_specials_land_in_the_winning_group(self):
        from pg_bonus_fields import valid_field
        # 同款第 1495 窗第 279 步。两种糖各连五格，随后各生成一枚火箭。
        board = [8,8,8,4,8,7,9,8,8,4,8,1,7,7,2,6,5,8,7,8,9,8,2,7,7,4,8,7,6,5,7,6,5,7,3,8]
        display = list(board)
        display[7] = display[13] = 10
        cp = {'7':{'ctw':{'5':[1.5,1.5]},'sp':0.06},'8':{'ctw':{'5':[1,1]},'sp':0.04}}
        wins = {'7':[[12,13,18,24,30]], '8':[[0,1,2,7,8]]}
        spin = dict(wp=wins, wsc={'7':5,'8':5}, sw={'7':[0.3,1.5],'8':[0.2,1]}, orl=board, rl=display,
                    pwp={'10':[13,7]}, fs=None, tgml=1)
        self.assertTrue(valid_field('candy_clusters',cp,spin))
        self.assertFalse(valid_field('candy_clusters',cp,{**spin,'wp':{**wins,'7':[[0,5,13,30,35]]}}))
        self.assertFalse(valid_field('candy_clusters',cp,{**spin,'pwp':{'10':[13,18]}}))
        self.assertFalse(valid_field('candy_clusters',{**cp,'7':{'ctw':{'5':[1.7,1.5]},'sp':0.06}},spin))
        refill = {'0':[8,8],'1':[9,8],'2':[7,7],'3':[7,8]}
        self.assertTrue(valid_field('candy_columns',refill,{**spin,'st':4}))
        self.assertFalse(valid_field('candy_columns',{**refill,'1':[8,9]},{**spin,'st':4}))

    def test_disjoint_groups_of_the_same_colour_are_not_pooled(self):
        from pg_bonus_fields import candy_components
        board = [1]*36
        for i in (0,1,6,7,28,29,34,35):
            board[i] = 5
        self.assertEqual(candy_components(board), {'5':[{0,1,6,7},{28,29,34,35}]})

    def test_bomb_award_uses_the_original_three_by_three(self):
        from pg_bonus_fields import valid_field
        # 第 282 步，巧克力炸弹在第 13 格，周围八格均为普通糖果。
        board = [6,9,4,4,8,7,6,9,4,5,6,1,6,100,9,6,5,8,9,6,9,9,2,7,8,7,7,8,7,5,9,4,8,5,7,3]
        prize = {'p':{'13':None},'s':100,'gml':1,'wa':[0.56,0.56],'dp':[6,7,8,12,14,18,19,20],
                 'pdp':{'100':[6,7,8,12,13,14,18,19,20]},'ods':None}
        spin = {'rl':board,'orl':board,'st':4}
        self.assertTrue(valid_field('candy_prize',prize,spin))
        self.assertFalse(valid_field('candy_prize',{**prize,'pdp':{'100':[0,7,8,12,13,14,18,19,20]}},spin))
        scatter = list(board)
        scatter[8] = 1
        self.assertFalse(valid_field('candy_prize',prize,{'rl':scatter,'orl':scatter,'st':4}))
        unmatched = list(board)
        unmatched[12] = 10
        self.assertFalse(valid_field('candy_prize',prize,{'rl':unmatched,'orl':unmatched,'st':4}))


class PendingTests(unittest.IsolatedAsyncioTestCase):
    def test_only_current_game_frame_subtree_supplies_protocol_rows(self):
        class Frame:
            def __init__(self,parent=None): self.parent_frame=parent
        root=Frame()
        game,other=Frame(root),Frame(root)
        cap=capture_runtime.Capture.__new__(capture_runtime.Capture)
        cap.target={'brand':'PG'}
        cap.protocol_frame=None
        from unittest.mock import Mock
        cap.protocol=Mock()
        rule={'kind':'rules','entry_row':1}
        cap.panel_evidence={'rules':rule}
        cap.prior_panel_evidence=[]
        doc=dict(type='document',method='GET',url='https://game.test/123/index.html')
        spin=dict(type='xhr',method='POST',url='https://game.test/game-api/test/v4/Spin')
        self.assertTrue(cap.accept_protocol_frame(game,doc))
        self.assertTrue(cap.accept_protocol_frame(Frame(game),spin))
        self.assertFalse(cap.accept_protocol_frame(other,spin))
        self.assertTrue(cap.accept_protocol_frame(other,doc))
        self.assertFalse(cap.accept_protocol_frame(game,spin))
        self.assertFalse(cap.accept_protocol_frame(other,{**doc,'url':'https://game.test/lobby'}))
        cap.protocol.reset_navigation.assert_called_once()
        self.assertEqual(cap.panel_evidence,{})
        self.assertEqual(cap.prior_panel_evidence,[rule])
        self.assertFalse(cap.accept_protocol_frame(other,spin))

    async def test_idle_window_rechecks_once_on_publish(self):
        import fp_live_revision
        with tempfile.TemporaryDirectory() as tmp, patch.object(capture_runtime,'DATA',Path(tmp)):
            target=dict(site='tes-108',brand='PG',externalId='108',name='Buffalo Win')
            cap=capture_runtime.Capture('http://127.0.0.1/',target=target,site_origin='http://127.0.0.1',fp_window_id='a'*32)
            cap.protocol.navigation=2
            cap.checked_release='a'*64
            with patch.object(fp_live_revision,'published',return_value='b'*64), patch.object(
                    cap.protocol,'analyze',return_value={'rule_readiness':{'status':'needs_capture'}}) as check:
                cap.check_published_rules('a'*64)
                self.assertIsNone(cap.protocol_job)
                cap.check_published_rules('b'*64)
                task=cap.protocol_job
                cap.check_published_rules('b'*64)
                self.assertIs(task,cap.protocol_job)
                await task
                cap.check_published_rules('b'*64)
                self.assertIsNone(cap.protocol_job)
                check.assert_called_once()
                cap.accepting=False
                cap.check_published_rules('c'*64)
                self.assertIsNone(cap.protocol_job)

    async def test_pending_finishes_even_for_unknown_protocol(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(capture_runtime,'DATA',Path(tmp)):
            target=dict(site='tes-108',brand='PG',externalId='108',name='Buffalo Win')
            cap=capture_runtime.Capture('http://127.0.0.1/',target=target,site_origin='http://127.0.0.1',fp_window_id='a'*32)
            async def refresh():
                cap.protocol_job=asyncio.create_task(cap.refresh_protocol())
                self.assertTrue(cap.snapshot(False)['protocol_evidence']['checking'])
                await cap.protocol_job
                return cap.snapshot(False)['protocol_evidence']
            empty=await refresh()
            self.assertFalse(empty['checking'])
            self.assertFalse(empty['checks']['gameInfo'])
            cap.protocol.revision+=1
            again=await refresh()
            self.assertFalse(again['checking'])
            cap.save_manifest()
            self.assertFalse(cap.snapshot()['protocol_evidence']['checking'])


class RejectedReentryTests(unittest.TestCase):
    def test_only_last_spin_of_same_game_with_different_recovered_id(self):
        from fp_settled_entry import rejected_reentry_detail
        route=('https://game.test','wild-coaster','v2')
        restored={'ls':{'si':{'sid':'90'}}}
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp); (path/'bodies').mkdir()
            raw=json.dumps({'dt':{'si':{'sid':'91'}},'err':{'cd':'1034','msg':'Invalid request'}}).encode()
            (path/'bodies/issue.json').write_bytes(raw)
            row=dict(id=7,method='POST',url=route[0]+'/game-api/wild-coaster/v2/Spin',state='complete',status=200,
                     body='bodies/issue.json',size=len(raw),sha256=sha256(raw).hexdigest(),mime='application/json')
            self.assertIn('第 7 行',rejected_reentry_detail(path,[row],route,restored,9))
            self.assertIsNone(rejected_reentry_detail(path,[row],route,{'ls':{'si':{'sid':'91'}}},9))
            self.assertIsNone(rejected_reentry_detail(path,[row,dict(row,url='https://game.test/game-api/other/v2/Spin')],route,restored,9))


class HalloweenReplacementTests(unittest.TestCase):
    def test_selected_positions_may_already_show_the_target_symbol(self):
        from pg_json_fields import _halloween_replacements
        before = [9,5,3,7,4,3,7,2,2,9,5,5,8,7,3,3,3,6,9,8]
        after = [3,5,3,7,4,3,3,2,2,9,3,5,8,3,3,3,3,6,9,3]
        cells = {str(i):3 for i in (0,2,6,10,13,15,16,19)}
        step = dict(orl=before, rl=after)
        self.assertTrue(_halloween_replacements({'sr':cells}, step))
        for invalid in ({k:v for k,v in cells.items() if k!='19'}, {**cells,'20':3}, {**cells,'6':4}):
            self.assertFalse(_halloween_replacements({'sr':invalid}, step))


class FixedLineCoverageTests(unittest.TestCase):
    def test_bidirectional_payouts_and_ways_symbol_numbers(self):
        steps = [{'lw': {'1': 1, '2': 5, '11': 2}}, {'lw': {'1': 3}}]
        report = fixed_line_coverage({'family': 'bidirectional-lines-held-wild', 'lines': list(range(10))}, steps)
        self.assertEqual(report['rule_paths'], 10)
        self.assertEqual(report['observed_paths'], 2)
        self.assertEqual(report['payouts_by_path'], {1: 3, 2: 1})
        self.assertEqual(report['unobserved_paths'], list(range(3, 11)))
        self.assertIsNone(fixed_line_coverage({'family': 'grouped-ways-cascade'}, steps))
