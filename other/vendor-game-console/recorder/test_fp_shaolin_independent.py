"""少林足球家族、开发和独立留出边界。测试全程使用本机临时 SQLite。"""
import copy
import sqlite3
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'converter/lib'))
from shaolin_lineage import allowed_ancestors,compare_boards
from ways_engine import CaptureGap


class IndependentRoundsTests(unittest.TestCase):
    def test_queen_five_choice_preserves_trigger_multiplier_only_on_selection(self):
        from pg_json_fields import _queen_bonus
        from pg_settled_round import queen_closed_choice
        cb=dict(sc=3,m=3)
        board=[1]*3+[2]*17
        trigger=dict(st=4,nst=3,aw=2,cbf=cb,rl=board)
        pick=dict(trigger,st=3,nst=21,tb=0,tbb=0,tw=0,
                  fs={'as':0,'s':5,'aw':0,'ft':2,'ts':5})
        self.assertTrue(_queen_bonus('cbf',cb,pick))
        self.assertTrue(queen_closed_choice([trigger,pick],ongoing=True))
        for bad in [dict(trigger,cbf=dict(cb,m=1)),dict(trigger,rl=board[::-1]),dict(trigger,nst=1)]:
            self.assertFalse(queen_closed_choice([bad,pick],ongoing=True))
        for bad in [dict(pick,tb=2),dict(pick,rl=[2]*20),dict(pick,st=21,fs=dict(pick['fs'],s=4))]:
            self.assertFalse(_queen_bonus('cbf',cb,bad))

    def test_formal_round_sources(self):
        import tempfile
        from shaolin_lineage import job_recordings
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            game=root/'game/fp/example'
            game.mkdir(parents=True)
            db=root/'instance/worklist/worklist.sqlite'
            db.parent.mkdir(parents=True)
            conn=sqlite3.connect(db)
            try:
                conn.executescript("""
                CREATE TABLE conversion_jobs(id,automatic,game_id);
                CREATE TABLE capture_verifications(game_id,job_id,scope);
                CREATE TABLE queue_items(game_id,batch_id,family,phase);
                CREATE TABLE queue_slots(batch_id,window_id);
                CREATE TABLE spin_runs(game_id,batch_id,window_id,closed,archived);
                INSERT INTO conversion_jobs VALUES(1,1,'g'),(2,1,'g'),(3,0,'g');
                INSERT INTO capture_verifications VALUES('g',1,'a');
                INSERT INTO queue_items VALUES('g','a',NULL,'finished'),('g','b','a','finished'),
                    ('g','c','c','finished'),('g','d','a','removed'),('g','e','a','current');
                INSERT INTO queue_slots SELECT batch_id,'w'||batch_id FROM queue_items;
                INSERT INTO spin_runs SELECT 'g','r'||batch_id,window_id,batch_id!='e',1 FROM queue_slots;
                """)
            finally:
                conn.close()
            self.assertEqual(job_recordings(game,'g',1),{('ra','wa'),('rb','wb')})
            converted=game.parent/'Converted'/game.name
            converted.parent.mkdir()
            game=game.rename(converted)
            self.assertEqual(job_recordings(game,'g',1),{('ra','wa'),('rb','wb')})
            self.assertIsNone(job_recordings(game,'g',3))
            for args in [('g',2),('g',1,'c'),('other',1),('g',3,'missing')]:
                with self.assertRaises(CaptureGap):
                    job_recordings(game,*args)

    def test_queen_waiting_choice_is_not_settlement(self):
        from pg_settled_round import queen_waiting_choice,queen_closed_choice
        start=dict(st=1,nst=4,tb=2,tbb=2,tw=1,aw=1,cs=.1,ml=1,blb=10,blab=8,bl=9,
                   cbf=dict(sc=3,m=1),rl=[1]*3+[2]*17,fs=None)
        end=dict(start,st=4,nst=3,tb=0,tbb=0,tw=0,blb=9,blab=9)
        self.assertTrue(queen_waiting_choice([start,end]))
        self.assertTrue(queen_waiting_choice([dict(start,nst=3)]))
        self.assertFalse(queen_closed_choice([start,end]))
        for bad in (dict(end,aw=2),dict(end,nst=1),dict(end,cbf=None),dict(end,rl=[2]*20),
                    dict(end,bl=8),dict(end,tb=2),dict(end,ml=2)):
            self.assertFalse(queen_waiting_choice([start,bad]))

    def test_queen_same_navigation_choice_is_one_paid_round(self):
        import tempfile
        from unittest.mock import patch
        from fp_protocol_evidence import ProtocolEvidence,QUEEN_PICK,_key
        origin='https://example.invalid'
        spin='/game-api/queen-of-bounty/v2/spin'
        start=dict(sid='1',psid='1',st=1,nst=3,cs=.1,ml=1,tb=2,tbb=2,tw=0,aw=0,
                   blb=10,blab=8,bl=8,cbf=dict(sc=3,m=1),rl=[1]*3+[2]*17,fs=None)
        def step(i):
            left=7-i
            return dict(start,sid=str(i),st=3 if i==2 else 21,nst=21 if left else 1,tb=0,tbb=0,blb=8,
                        fs={'as':0,'ft':2,'ts':5,'s':left,'aw':0})
        def row(i,path,si):
            return dict(id=i,url=origin+path,method='POST' if i else 'GET',status=200,
                        mime='application/json',type='xhr',body='unused',request_headers=[],
                        form_request=True,sha=str(i)*64,_pg_dt={'si':si})
        rows=[row(0,'/84/index.html',{}),row(1,spin,start),row(2,QUEEN_PICK,step(2))]
        rows.extend(row(i,spin,step(i)) for i in range(3,8))
        def check(items):
            with tempfile.TemporaryDirectory() as d,patch('fp_protocol_evidence._spin'):
                obj=ProtocolEvidence(Path(d),dict(site='tes-84',brand='PG',externalId='84'),'w','b')
                route=(_key(origin+spin)[0],'queen-of-bounty','v2')
                obj._profile=lambda *a:(True,True,route,None,'',None)
                report={'checks':{}}
                obj._analyze(0,items,report)
                return report
        done=check(rows)
        self.assertEqual(done['paid_rounds'],1)
        self.assertFalse(done['round_open'])
        self.assertTrue(check(rows[:-1])['round_open'])
        self.assertTrue(check(rows[:2]+rows[3:])['blocked'])
        self.assertTrue(check(rows[:2]+[dict(rows[2],url=origin+spin)]+rows[3:])['blocked'])
        self.assertTrue(check(rows[:-1]+[row(7,spin,dict(step(7),aw=1))])['blocked'])

    def test_gladiator_observed_settlement(self):
        from gladiator_audit import audit,RuleGap,score,amount
        table=[dict.fromkeys(('3','4','5'),1) for _ in range(11)]
        for symbol,rate in [(3,10),(4,8),(9,3)]:
            table[symbol-2]['4']=rate
        board=[9,3,4,0,3,7,3,4,3,3,8,9,7,4,3,9,2,8,7]
        _,ways,_,pays=score(board,amount('.10'),table)
        self.assertEqual(ways,{'3':6,'4':1,'9':1})
        self.assertEqual(sum(pays.values()),amount('7.10'))
        board=[2]*3+[3]*4+[4]*5+[5]*4+[6]*3
        step=dict(st=1,nst=1,orl=board,rl=board,wp=None,snww=None,rwsp=None,lw=None,
                  sc=0,gm=0,tw=0,ctw=0,ssaw=0,actw=0,aw=0,tb=2,tbb=2,cs=.01,ml=10)
        self.assertEqual(audit([step],table)['rounds'],1)
        for bad in [dict(tw=.01),dict(nst=21),dict(wm={'1':2}),dict(tb=0)]:
            with self.assertRaises(RuleGap):
                audit([dict(step,**bad)],table)

    def test_gladiator_new_cascade_and_free(self):
        from gladiator_generate import generate,derive,probe
        from gladiator_audit import audit,RuleGap,amount
        table=[dict.fromkeys(('3','4','5'),1) for _ in range(11)]
        # 三枚散布进入免费局，第一局百搭参与三列中奖，消除后揭示倍率。
        free_index=0
        def draw(st,col,n):
            nonlocal free_index
            if st==1:
                return [1]+[col+2]*(n-1) if col<3 else [col+2]*n
            if st==21:
                if col==0:
                    free_index+=1
                if free_index==1 and col<3:
                    return [0 if col==1 else 9]+[col+2]*(n-1)
                return [col+2]*n
            return [col+2]*n
        steps=generate(table,.01,10,draw,lambda i:3)
        self.assertEqual(audit(steps,table)['free_spins'],10)
        self.assertEqual(steps[-1]['aw'],amount('.30'))
        self.assertEqual(derive(steps,table),len(steps))
        self.assertEqual(steps[0]['ge'],[2,11])
        self.assertEqual(steps[0]['np'],amount('-2'))
        self.assertEqual(steps[2]['fstc'],{'21':1,'22':1})
        self.assertEqual(steps[2]['pcwc'],1)
        self.assertEqual(steps[-1]['fstc'],{'21':10,'22':1})
        self.assertEqual(steps[-1]['ge'],[1,11])
        for key,bad in [('ge',[1,11]),('fstc',{'21':2}),('np',999),('cwc',0),('pcwc',0),
                        ('rns',{'8':[1]}),('ptbr',[99]),('wpl',[99]),('ml',11)]:
            changed=copy.deepcopy(steps)
            changed[2][key]=bad
            with self.subTest(key=key), self.assertRaises(RuleGap):
                derive(changed,table)
        self.assertEqual(probe(steps,steps,table,2),probe(steps,steps,table,2))
        damaged=copy.deepcopy(steps)
        damaged[1]['fstc']={'21':99}
        with self.assertRaises(RuleGap):
            probe(damaged,steps,table,2)
        with self.assertRaises(RuleGap):
            probe(steps,damaged,table,2)
        steps[-1]['aw']=0
        with self.assertRaises(RuleGap):
            derive(steps,table)
        with self.assertRaises(RuleGap):
            generate(table,.01,10,lambda s,c,n:[1]*n,lambda i:3)

    def test_gladiator_shared_wild_order(self):
        from gladiator_generate import generate,derive
        from gladiator_audit import RuleGap
        table=[dict.fromkeys(('3','4','5'),1) for _ in range(11)]
        # 首列的 10 排在 3 前面。第二列共享百搭，第三列两种符号都命中。
        columns=[[10,3,8],[0,7,7,7],[10,3,9,9,9],[5]*4,[6]*3]
        def draw(st,col,n):
            return columns[col] if st==1 else [col+2]*n
        steps=generate(table,.01,10,draw,lambda i:2)
        self.assertEqual(steps[0]['wpl'],[1,3,8,0,7])
        self.assertEqual(steps[0]['ptbr'],[1,8,0,7])
        self.assertEqual(derive(steps,table),len(steps))
        steps[0]['wpl'].sort()
        with self.assertRaises(RuleGap):
            derive(steps,table)

    def test_gladiator_resume_waits_for_last_cascade(self):
        from pg_settled_round import warm_free_counts
        from fp_protocol_evidence import ProtocolEvidence
        from unittest.mock import patch
        origin='https://example.invalid'
        game=('gladiators-glory','v2')
        free={'ssaw':.4,'cmbv':0,'pmbv':0,'lwa':0,'as':0,'s':0,'aw':25.8,'ts':10}
        prev=dict(sid='8',psid='1',st=21,nst=22,rl=[2]*19,fs=free,cs=.1,ml=1,
                  tb=0,tbb=0,tw=0,aw=26.2,blb=10,blab=10,bl=10)
        end=dict(prev,sid='9',st=22,nst=1,tw=.4,aw=26.6,bl=10.4,fs=dict(free,aw=26.2))
        self.assertEqual(warm_free_counts(prev,game),(10,0,0))
        for bad in (dict(prev,tw=.4,bl=10.4),dict(prev,fs=dict(free,ts=15)),
                    dict(prev,tb=1),dict(prev,nst=21),dict(prev,st=4),dict(prev,rl=[2]*22)):
            self.assertIsNone(warm_free_counts(bad,game))
        info=dict(id=1,status=200,sha='a',url=origin+'/game-api/gladiators-glory/v2/GameInfo/Get',
                  _pg_dt={'ls':{'si':prev}})
        def check(steps):
            report={'last_response_sha256':'b'}
            rows=[dict(id=i+2,status=200,sha='b',_pg_dt={'si':step}) for i,step in enumerate(steps)]
            with patch('fp_protocol_evidence._spin'):
                ProtocolEvidence._resumed_free_round([info],rows,(origin,*game),None,report)
            return report
        self.assertTrue(check([])['round_open'])
        self.assertEqual(check([end])['settled_reward_sha256'],'b')
        for bad in (dict(end,aw=26.61),dict(end,psid='3'),dict(end,fs=dict(free,aw=25.8)),
                    dict(end,bl=10),dict(end,st=21)):
            result=check([bad])
            self.assertTrue(result['blocked'])
            self.assertNotIn('settled_reward_sha256',result)

    def test_outbreak_resume_does_not_count_another_bet(self):
        from pg_settled_round import warm_free_counts
        from fp_protocol_evidence import ProtocolEvidence
        from unittest.mock import patch
        origin='https://example.invalid'
        game=('zombie-outbreak','v2')
        free={'ssaw':0,'rc':0,'as':0,'s':1,'aw':0,'ts':15}
        prev=dict(sid='8',psid='1',st=21,nst=21,rl=[2]*22,fs=free,cs=.1,ml=1,
                  tb=0,tbb=0,tw=0,aw=1,blb=10,blab=10,bl=10)
        end=dict(prev,sid='9',nst=1,tw=2,aw=3,bl=12,fs=dict(free,s=0,aw=2,ssaw=2))
        self.assertEqual(warm_free_counts(prev,game),(15,1,0))
        for bad in (dict(prev,fs=dict(free,rc=1)),dict(prev,bl=11),dict(prev,nst=1),
                    dict(prev,tb=1),dict(prev,rl=[1]*21)):
            self.assertIsNone(warm_free_counts(bad,game))
        info=dict(id=1,status=200,sha='a',url=origin+'/game-api/zombie-outbreak/v2/GameInfo/Get',
                  _pg_dt={'ls':{'si':prev}})
        def check(step):
            report={'last_response_sha256':'b'}
            row=dict(id=2,status=200,sha='b',_pg_dt={'si':step})
            with patch('fp_protocol_evidence._spin'):
                ProtocolEvidence._resumed_free_round([info],[row],(origin,*game),None,report)
            return report
        ok=check(end)
        self.assertFalse(ok['round_open'])
        self.assertEqual(ok['settled_reward_sha256'],'b')
        self.assertFalse(ok.get('paid_rounds'))
        for bad in (dict(end,aw=3.01),dict(end,psid='4'),dict(end,blab=11),dict(end,st=22)):
            result=check(bad)
            self.assertTrue(result['blocked'])
            self.assertNotIn('settled_reward_sha256',result)

    def test_royale_observed_smc(self):
        from pg_json_fields import read_extension
        def check(v, **changes):
            si=dict(rl=[1]*19,st=21,fs={'s':1},smcp=[1])
            si.update(changes)
            return read_extension(('battleground-royale','v2'),'smc',v,si)
        self.assertEqual(check(3,st=1),('smc',3))
        self.assertEqual(check(5),('smc',5))
        self.assertEqual(check(5,st=22),('smc',5))
        for v,changes in [(7,{}),(5.0,{}),(5,dict(st=1)),(5,dict(fs=None)),(5,dict(smcp=[])),(5,dict(rl=[1]))]:
            with self.assertRaises(ValueError):
                check(v,**changes)

    def test_royale_base_wild_and_carry(self):
        from pg_json_fields import read_extension
        original=[8,2,9,3,11,5,10,8,9,5,12,7,7,12,8,11,9,11,10]
        result=original.copy()
        result[5]=result[9]=0
        row=dict(st=1,fs=None,orl=original,rl=result,smcp=[5,9])
        def read(**changes):
            return read_extension(('battleground-royale','v2'),'smc',5,dict(row,**changes))
        self.assertEqual(read(),('smc',5))
        self.assertEqual(read(st=4,orl=result),('smc',5))
        for bad in [dict(smcp=[5]),dict(smcp=[5,9,9]),dict(smcp=[5,19]),
                    dict(rl=original),dict(orl=[6]+original[1:]),dict(st=21),dict(fs={})]:
            with self.assertRaises(ValueError):
                read(**bad)

    def test_queen_choice_replay(self):
        from pg_player_selection import QUEEN_PICK,QUEEN_SPIN
        from offline_samples import SampleReplay,_bet
        player=SampleReplay(dict(spin_paths=[QUEEN_SPIN],game_info={},fixed={},rounds={}))
        player.pending=[dict(st=3,nst=21,fs=dict(ft=2),tb=0,tw=0)]
        player.selected_bet=_bet(.01,10)
        player.ledger=[[]]
        player.last={'sid':'7'}
        data=dict(cs=.01,ml=10,id='7',pft='2')
        before=player.balance
        for path,form in [(QUEEN_SPIN,data),(QUEEN_PICK,dict(data,pft='1'))]:
            self.assertEqual(player._respond('POST',path,form)[0],409)
        self.assertEqual(len(player.pending),1)
        answer=player._respond('POST',QUEEN_PICK,data)
        self.assertEqual(answer[0],200)
        self.assertEqual(player._respond('POST',QUEEN_PICK,data)[1]['dt'],answer[1]['dt'])
        self.assertEqual(player.balance,before)
        self.assertEqual(len(player.ledger[0]),1)

    def test_queen_completed_choice(self):
        from pg_settled_round import queen_closed_choice
        from pg_json_fields import read_extension
        def free(left):
            return dict(s=left,ts=20,aw=0,ft=0,**{'as':0})
        steps=[dict(st=4,nst=3,aw=2),dict(st=3,nst=21,tb=0,tw=0,aw=2,fs=free(20))]
        steps.extend(dict(st=21,nst=21 if n else 1,tb=0,tw=0,aw=2,fs=free(n)) for n in reversed(range(20)))
        self.assertTrue(queen_closed_choice(steps))
        for bad in (steps[:-1],steps[:1]+steps[2:],steps[:-1]+[dict(steps[-1],tb=1)],
                    steps[:-1]+[dict(steps[-1],fs=free(1))]):
            self.assertFalse(queen_closed_choice(bad))
        si=dict(rl=[1]*20,fs=free(9),st=21,nst=21)
        read_extension(('queen-of-bounty','v2'),'cbf',dict(sc=0,m=5),si)
        with self.assertRaises(ValueError):
            read_extension(('queen-of-bounty','v2'),'cbf',dict(sc=0,m=20),si)

    def test_gladiator_free(self):
        from pg_json_fields import read_extension
        def read(x):
            return read_extension(('gladiators-glory','v2'),'fs',x,dict(rl=[1]*19,st=22,nst=21))
        x=dict(cmbv=0,ssaw=6.6,pmbv=0,aw=6.6,lwa=0,s=9,ts=10)
        x['as']=0
        self.assertEqual(read(x),('fs',x))
        for bad in (dict(x,s=11),dict(x,ts=True),dict(x,aw=-1),dict(x,other=0),dict(x,**{'as':2})):
            with self.assertRaises(ValueError):
                read(bad)

    def test_gladiator_position_map(self):
        from pg_json_fields import read_extension
        board=[10,10,12,2,12,20,7,9,10,11,12,8,11,10,2,7,2,8,7]
        def read(value):
            return read_extension(('gladiators-glory','v2'),'cwsp',value,{'rl':board})
        for value in (None,{}, {'3':5}):
            self.assertEqual(read(value),('cwsp',value))
        for bad in ({'3':6},{'19':5},{'03':5},{'3':True},{'3':19},{'3':5,'2':5},[]):
            with self.assertRaises(ValueError):
                read(bad)

    def test_queen_five_choice_and_cascade(self):
        from pg_json_fields import read_extension
        from pg_settled_round import queen_closed_choice
        game=('queen-of-bounty','v2')
        def step(st,nst,left,m):
            fs={'as':0,'ft':2,'ts':5,'s':left,'aw':0}
            return dict(rl=[1]*20,st=st,nst=nst,fs=fs,cbf=dict(sc=0,m=m),tb=0,tw=0,aw=0)
        chain=[dict(st=1,nst=3,aw=0),step(3,21,5,1),step(21,22,4,6),step(22,21,4,12)]
        chain.extend(step(21,21 if n else 1,n,6) for n in reversed(range(4)))
        for s in chain[1:]:
            for k in ('fs','cbf'):
                self.assertEqual(read_extension(game,k,s[k],s),(k,s[k]))
        self.assertTrue(queen_closed_choice(chain))
        self.assertTrue(queen_closed_choice(chain[:2],ongoing=True))
        self.assertFalse(queen_closed_choice(chain[:2]))
        self.assertFalse(queen_closed_choice(chain,ongoing=True))
        self.assertFalse(queen_closed_choice(chain[:1]+chain[2:]))
        self.assertFalse(queen_closed_choice(chain[:-1]))
        for k,v,s in [('cbf',dict(sc=0,m=12),chain[1]),('cbf',dict(sc=0,m=1),chain[2]),
                      ('fs',dict(chain[1]['fs'],ts=10),chain[1]),('fs',dict(chain[-1]['fs'],s=1),chain[-1])]:
            with self.assertRaises(ValueError):
                read_extension(game,k,v,s)

    def test_queen_ten_choice_retains_trigger_multiplier(self):
        from pg_json_fields import read_extension
        fs={'as':0,'s':10,'aw':0,'ft':1,'ts':10}
        row=dict(st=3,nst=21,tb=0,tbb=0,tw=0,fs=fs,rl=[1]*3+[2]*17)
        def read(**changes):
            return read_extension(('queen-of-bounty','v2'),'cbf',dict(sc=3,m=1),dict(row,**changes))
        self.assertEqual(read()[1]['m'],1)
        for bad in [dict(st=21),dict(nst=1),dict(tbb=2),dict(tw=1),dict(rl=[2]*20),
                    dict(fs=dict(fs,s=9)),dict(fs=dict(fs,aw=1))]:
            with self.assertRaises(ValueError):
                read(**bad)

    def test_queen_selected_ten_and_outbreak_right(self):
        from pg_json_fields import read_extension
        fs={'as':0,'s':10,'aw':0.0,'ft':1,'ts':10}
        si=dict(rl=[1]*20,st=3,nst=21,fs=fs)
        def read(k,v):
            return read_extension(('queen-of-bounty','v2'),k,v,si)
        self.assertEqual(read('fs',fs),('fs',fs))
        self.assertEqual(read('cbf',dict(sc=3,m=3))[1]['m'],3)
        for v in (dict(fs,ft=True),dict(fs,s=11),dict(fs,ft=2),dict(fs,aw=-1)):
            with self.assertRaises(ValueError):
                read('fs',v)
        with self.assertRaises(ValueError):
            read('cbf',dict(sc=3,m=5))
        # 原窗 1840 第 395 行已证实右侧标记可以到 2。
        for v in (1,2):
            self.assertEqual(read_extension(('zombie-outbreak','v2'),'rml',v,dict(rl=[1]*22)),('rml',v))
        with self.assertRaises(ValueError):
            read_extension(('zombie-outbreak','v2'),'rml',3,dict(rl=[1]*22))


    def test_outbreak_free_trigger(self):
        from pg_json_fields import read_extension
        si=dict(rl=[1]*22,st=1,nst=21,sc=3)
        fs={'ssaw':0.0,'rc':0,'as':0,'s':15,'aw':0.0,'ts':15}
        def read(x):
            return read_extension(('zombie-outbreak','v2'),'fs',x,si)
        self.assertEqual(read(fs),('fs',fs))
        for bad in (dict(fs,s=16),dict(fs,ts=17,s=17),dict(fs,rc=False),dict(fs,aw=-1),dict(fs,extra=0)):
            with self.assertRaises(ValueError):
                read(bad)


    def test_bounty_and_outbreak_recorded_cascades(self):
        from pg_json_fields import read_extension
        for slug,size,key,good,bad in (
            ('queen-of-bounty',20,'cbf',[dict(sc=2,m=n) for n in (1,2,3,5)],
             [dict(sc=2,m=4),dict(sc=2,m=True),dict(sc=21,m=1),dict(sc=1,m=3,extra=0)]),
            ('zombie-outbreak',22,'cc',list(range(7)),[-1,True,'2',7]),
            ('zombie-outbreak',22,'lml',[0,1,2],[3,False,'2'])):
            for val in good:
                self.assertEqual(read_extension((slug,'v2'),key,val,dict(rl=[1]*size)),(key,val))
            for val in bad:
                with self.assertRaises(ValueError):
                    read_extension((slug,'v2'),key,val,dict(rl=[1]*size))


    def test_fireworks_missing_column_requires_independent_material(self):
        from wild_fireworks import training_gaps
        def step(st,nst):
            return dict(st=st,nst=nst,orl=[2]*20,rl=[2]*20,baf=dict(wa=[0]*5,ewc=[0]*5))
        paid,free,drop=step(1,1),step(21,22),step(22,1)
        free['rl'][0]=0
        drop['baf']['wa'][0]=1
        drop['rns']=[[3] for _ in range(5)]
        self.assertEqual(training_gaps([paid,free,drop]),[])
        drop['rns'][4]=[0]
        self.assertEqual(training_gaps([paid,free,drop]),['火树赢花还缺第5列普通补位样本'])


    def test_hallow_development_requires_all_three_observations(self):
        from hallow_win import development_gaps as missing
        plain=dict(st=1,nst=1,sc=0)
        mini=dict(plain,mhf=True)
        moving=dict(st=3,nst=3,bns=dict(wm=[2]))
        end=dict(st=3,nst=1)
        self.assertEqual(missing([mini,moving,end]),[])
        self.assertEqual(len(missing([plain]*300)),3)
        self.assertEqual(len(missing([dict(mini,sc=1),moving,end])),1)
        self.assertEqual(len(missing([mini,end])),1)
        self.assertEqual(len(missing([mini,moving])),1)


    def test_anubis_keeps_sampling_but_never_accepts_known_gap(self):
        from compile_engine import require_anubis_multiplier, RuleGap
        for fields, expected in [([], []), (['pgm'], [7])]:
            result = {}
            with self.assertRaises(CaptureGap):
                require_anubis_multiplier([dict(step=7, differences=fields)], result)
            self.assertEqual(result['pgm_counterexamples'], expected)
        with self.assertRaisesRegex(RuleGap, 'tw'):
            require_anubis_multiplier([dict(step=7, differences=['pgm','tw'])], {})


    def test_ice_training_requires_v4_and_disjoint_full_rounds(self):
        from hallow_development import contract,disjoint_training
        path='/game-api/the-great-icescape/v4/Spin'
        b=dict(bootstrap_game='the-great-icescape',bootstrap_version='v4',
               origin_routes={'https://example.invalid':['POST '+path]},spin_paths=[path],
               game_info={'entry':dict(mxl=25,maxwm=50000)})
        self.assertEqual(contract(b)[0],'the-great-icescape')
        with self.assertRaises(CaptureGap):
            contract(dict(b,bootstrap_version='v2'))
        def step(n):
            return dict(st=1,nst=1,rl=[n]*25)
        training,proof=disjoint_training([step(10)],[step(i) for i in range(2,11)],25)
        self.assertEqual(len(training),8)
        self.assertEqual(len(proof['excluded_rounds']),1)
        with self.assertRaises(CaptureGap):
            disjoint_training([step(10)],[step(i) for i in range(2,11)],20)

    def test_midas_route_is_case_sensitive(self):
        from hallow_development import contract
        origin='https://example.invalid'
        route='/game-api/midas-fortune/v4/spin'
        b=dict(bootstrap_game='midas-fortune',bootstrap_version='v4',origin_routes={origin:['POST '+route]},
               spin_paths=[route],game_info={'entry':dict(mxl=25)})
        self.assertEqual(contract(b)[0],'midas-fortune')
        other=route.replace('/spin','/Spin')
        with self.assertRaises(CaptureGap):
            contract(dict(b,origin_routes={origin:['POST '+other]},spin_paths=[other]))

    def test_hallow_prefix_never_closes_reward(self):
        from pg_settled_round import hallow_closed_bonus,warm_free_counts
        route=('mr-hallow-win','v2')
        a=dict(st=1,nst=3,rl=[1]*3+[5]*17,sc=3,cs=.01,ml=10,tb=3,tbb=3,tw=0,aw=0,
               sid='1',psid='1',blb=20,blab=17,bl=17,bns=dict(s=8,ts=8,aw=0))
        b=dict(a,st=3,rl=[5]*20,sc=0,tb=0,tbb=0,tw=9,aw=9,sid='2',blb=17,bl=26,
               bns=dict(s=7,ts=8,aw=9),fstc={'3':1})
        self.assertEqual(warm_free_counts(b,route),(8,7,0))
        self.assertTrue(hallow_closed_bonus([a,b],ongoing=True))
        self.assertFalse(hallow_closed_bonus([a,b]))
        self.assertFalse(hallow_closed_bonus([a,dict(b,aw=10)],ongoing=True))
        self.assertIsNone(warm_free_counts(dict(b,nst=1),route))

    def test_last_cascade_requires_exact_wallet(self):
        from fp_settled_entry import terminal_amounts
        a=dict(sid='101',psid='101',st=1,nst=4,tb=2,tw=0,blb=10,blab=8,bl=8,aw=0)
        b=dict(a,sid='102',st=4,tb=0,blb=8)
        c=dict(b,sid='103',nst=1,tw=4.5,aw=4.5,bl=12.5)
        receipts=[('101',20000,0,80000),('103',0,45000,125000)]
        self.assertTrue(terminal_amounts([a,b,c],receipts))
        for end in (dict(c,aw=5),dict(c,nst=4),dict(c,psid='202'),dict(c,bl=12)):
            self.assertFalse(terminal_amounts([a,b,end],receipts))
        for bad in (receipts[:1],receipts+receipts,receipts[:1]+[('103',0,45000,125001)]):
            self.assertFalse(terminal_amounts([a,b,c],bad))

    def test_macau_closed_free_requires_every_step(self):
        from pg_settled_round import macau_complete_free
        paid=dict(sid='100',psid='100',st=1,nst=4,tb=2,tbb=2,tw=1,aw=1,cs=.1,ml=1,
                  blb=10,blab=8,bl=9,rl=[2]*30,sc=3)
        def step(i,left):
            return dict(paid,sid=str(101+i),st=21 if i else 4,nst=21 if left else 1,
                        tb=0,tbb=0,tw=0,blb=9,blab=9,sc=0 if i else 4,
                        fs=dict(ts=15,s=left,aw=0,nosa=0 if i else 15,m=1,nm=1))
        rows=[paid]+[step(i,15-i) for i in range(16)]
        self.assertTrue(macau_complete_free(rows))
        self.assertFalse(macau_complete_free(rows[:4]+rows[5:]))
        self.assertFalse(macau_complete_free(rows[:-1]))
        for change in (dict(bl=11),dict(aw=2),dict(psid='999'),dict(sid='101')):
            self.assertFalse(macau_complete_free(rows[:-1]+[dict(rows[-1],**change)]))

    def test_ninja_zero_end_requires_middle_receipt(self):
        from fp_settled_entry import terminal_amounts
        a=dict(sid='501',psid='501',st=1,nst=4,tb=2,tw=1,blb=10,blab=8,bl=9,aw=1)
        b=dict(a,sid='502',st=4,tb=0,tw=3,blb=9,blab=9,bl=12,aw=4)
        c=dict(b,sid='503',nst=1,tw=0,blb=12,blab=12)
        rows=[('501',20000,10000,90000),('502',0,30000,120000)]
        self.assertFalse(terminal_amounts([a,b,c],rows))
        self.assertTrue(terminal_amounts([a,b,c],rows,require_last=False))
        for bad in (rows[:1],rows*2,rows[:1]+[('502',0,30001,120000)]):
            self.assertFalse(terminal_amounts([a,b,c],bad,require_last=False))
        self.assertFalse(terminal_amounts([a,b,dict(c,nst=4)],rows,require_last=False))

    def test_banquet_zero_final_requires_all_intermediate_receipts(self):
        from fp_settled_entry import terminal_amounts
        a = dict(sid='701', psid='701', st=1, nst=4, tb=2, tw=1, aw=1, blb=10, blab=8, bl=9)
        b = dict(a, sid='702', st=4, tb=0, tw=.6, aw=1.6, blb=9, blab=9, bl=9.6)
        c = dict(b, sid='703', nst=1, tw=0, blb=9.6, blab=9.6)
        rows = [('701',20000,10000,90000), ('702',0,6000,96000)]
        self.assertTrue(terminal_amounts([a,b,c], rows, require_last=False))
        self.assertFalse(terminal_amounts([a,b,c], rows[:1], require_last=False))
        self.assertFalse(terminal_amounts([a,b,dict(c, psid='other')], rows, require_last=False))

    def test_bonus_requires_exact_reentry_and_settlement(self):
        from verified_bonus_training import continuous
        a=dict(psid='p',sid='a',st=1,nst=21,cs=.01,ml=10,tb=2,bl=8,rl=[3],fs={'s':1},aw=0)
        b=dict(a,sid='b',st=21,nst=1,tb=0,blb=8)
        check=lambda last,opening:continuous([(1,None,a,None),(9,None,last,opening)])
        self.assertTrue(check(b,a))
        for bad in (None,dict(a,sid='other'),dict(a,fs={'s':2}),dict(a,rl=[1])):
            self.assertFalse(check(b,bad))
        for bad in (dict(b,psid='q'),dict(b,blb=9),dict(b,nst=21),dict(b,tb=2)):
            self.assertFalse(check(bad,a))

    def setUp(self):
        self.conn=sqlite3.connect(':memory:')
        self.addCleanup(self.conn.close)
        self.conn.executescript("""
          CREATE TABLE queue_items(batch_id TEXT,game_id TEXT,family TEXT,phase TEXT,sequence INTEGER);
          CREATE TABLE queue_slots(window_id TEXT,source_id TEXT,batch_id TEXT);
          INSERT INTO queue_items VALUES ('root','tes-67',NULL,'finished',1),('parent','tes-67','root','finished',2),('child','tes-67','root','failed',3),('foreign','tes-67',NULL,'finished',4);
          INSERT INTO queue_slots VALUES ('w0',NULL,'root'),('w1','w0','parent'),('w2','w1','child'),('w3',NULL,'foreign');
        """)

    def test_hallow_excludes_whole_duplicate_rounds_only_from_training(self):
        from hallow_development import disjoint_training
        def row(n,st=1,nst=1):
            return dict(st=st,nst=nst,rl=[n]*20,orl=[n]*20)
        primary=[row(9,1,3),row(8,3,1)]
        training=[row(i) for i in range(8)]+copy.deepcopy(primary)+[row(0)]
        original=copy.deepcopy((primary,training))
        kept,report=disjoint_training(primary,training)
        self.assertEqual((primary,training),original)
        self.assertEqual(kept,training[:8])
        self.assertEqual(report['shared_round_boards'],0)
        self.assertEqual([r['reason'] for r in report['excluded_rounds']],['primary_overlap','development_duplicate'])
        with self.assertRaises(CaptureGap):
            disjoint_training(primary,training[1:-1])
        with self.assertRaises(CaptureGap):
            disjoint_training(primary,training[:9])

    def test_variable_size_preserves_holdout_and_rejects_wrong_game(self):
        from hallow_development import contract,disjoint_training
        for game,size in [('leprechaun-riches',36),('dreams-of-macau',30),('lucky-clover-riches',30),('wild-fireworks',20)]:
            path='/game-api/'+game+'/v2/'+('spin' if game=='wild-fireworks' else 'Spin')
            bundle=dict(bootstrap_game=game,bootstrap_version='v2',game_info={'info':{}},
                        spin_paths=[path],origin_routes={'source':['POST '+path]})
            self.assertEqual(contract(bundle)[0],game)
            with self.assertRaises(CaptureGap):
                contract(dict(bundle,bootstrap_game='mr-hallow-win'))
            with self.assertRaises(CaptureGap):
                contract(dict(bundle,bootstrap_version='v4'))
            rows=[dict(st=1,nst=1,rl=[i]*size) for i in range(9)]
            kept,proof=disjoint_training(rows[-1:],rows,size)
            self.assertEqual(kept,rows[:-1])
            self.assertEqual(proof['excluded_rounds'][0]['reason'],'primary_overlap')
            with self.assertRaises(CaptureGap):
                disjoint_training(rows[-1:],rows,30 if size==20 else 20)

    def test_warm_v2_needs_matching_complete_start(self):
        from fp_sources import matches_primary
        for number in ('60','79','83','1601012'):
            entry=(('host',f'/{number}/index.html'),'entry')
            main=('cdn',f'/{number}/assets/main/index.test.js')
            js=('cdn','/shared/loader.js')
            full=('saved',entry,[],{main:{'m'},js:{'loader'}})
            warm=('cached',entry,[],{js:{'loader'}})
            primary={main:{'m'}}
            self.assertTrue(matches_primary(warm,full,entry,primary,{'saved'}))
            self.assertFalse(matches_primary(warm,full,entry,{main:{'wrong'}},{'saved'}))
            self.assertFalse(matches_primary(warm,full,entry,primary,set()))
            self.assertFalse(matches_primary((*warm[:3],{js:{'other'}}),full,entry,primary,{'saved'}))

    def test_latest_cached_entry_can_use_earlier_full_entry_of_same_window(self):
        from fp_sources import independent_loads
        entry=(('host','/83/index.html'),'entry')
        main=('cdn','/83/assets/main/index.test.js')
        js=('cdn','/shared/loader.js')
        def load(s,n,assets):
            return s,entry,[dict(fp_row_id=n)],assets
        warm=load('old',9,{js:{'loader'}})
        def eligible(s,n,h):
            full=load(s,n,{main:{h},js:{'loader'}})
            return warm in list(independent_loads([warm,full],warm,entry,{main:{'m'}},'current',{'old','other'}))
        self.assertTrue(eligible('old',1,'m'))
        self.assertFalse(eligible('other',1,'m'))
        self.assertFalse(eligible('old',10,'m'))
        self.assertFalse(eligible('old',1,'wrong'))

    def test_cached_loader_requires_matching_family_entry_and_script(self):
        from fp_sources import matches_primary
        entry=(('host','/35/index.html'),'entry')
        main=('host','/35/assets/main/index.test.js')
        shared=('host','/shared/loader.js')
        anchor=('saved',entry,[],{main:{'main'},shared:{'shared'}})
        cached=('cached',entry,[],{shared:{'shared'}})
        self.assertTrue(matches_primary(cached,anchor,entry,{main:{'main'}},{'saved'}))
        self.assertFalse(matches_primary(cached,anchor,entry,{main:{'main'}},set()))
        self.assertFalse(matches_primary(cached,anchor,entry,{main:{'wrong'}},{'saved'}))
        self.assertFalse(matches_primary(cached,anchor,entry,{main:{'main'},shared:{'wrong'}},{'saved'}))
        self.assertFalse(matches_primary(cached,anchor,(entry[0],'other'),{main:{'main'}},{'saved'}))

    def test_exact_ancestors(self):
        family,rows=allowed_ancestors(self.conn,'tes-67','w2','root')
        self.assertEqual(family,'root')
        self.assertEqual([r['window'] for r in rows],['w2','w1','w0'])

    def test_new_budget_stops_at_own_root(self):
        self.conn.execute("UPDATE queue_items SET family='root' WHERE batch_id='root'")
        self.conn.execute("UPDATE queue_items SET sequence=0 WHERE batch_id='foreign'")
        self.conn.execute("UPDATE queue_slots SET source_id='w3' WHERE window_id='w0'")
        family, rows=allowed_ancestors(self.conn,'tes-67','w2','root')
        self.assertEqual([r['window'] for r in rows],['w2','w1','w0'])
        self.conn.execute("UPDATE queue_slots SET source_id='w2' WHERE window_id='w0'")
        with self.assertRaises(CaptureGap):
            allowed_ancestors(self.conn,'tes-67','w2','root')

    def test_cross_family_broken_and_withdrawn(self):
        for statement in ["UPDATE queue_items SET phase='removed' WHERE batch_id='parent'",
                          "UPDATE queue_items SET phase='removed' WHERE batch_id='root'",
                          "UPDATE queue_slots SET source_id='w3' WHERE window_id='w2'",
                          "UPDATE queue_slots SET source_id='absent' WHERE window_id='w2'",
                          "UPDATE queue_items SET family='foreign' WHERE batch_id='parent'"]:
            with self.subTest(statement=statement):
                self.conn.execute('SAVEPOINT bad')
                self.conn.execute(statement)
                with self.assertRaises(CaptureGap):
                    allowed_ancestors(self.conn,'tes-67','w2','root')
                self.conn.execute('ROLLBACK TO bad');self.conn.execute('RELEASE bad')
        with self.assertRaises(CaptureGap):
            allowed_ancestors(self.conn,'tes-67','w3','root')

    def test_copy_with_changed_ids_and_balances(self):
        def move(st,nst,reel):
            return dict(st=st,nst=nst,rl=[reel]*20,sid='1',psid='1',blb=99,bl=100)
        chain=[move(1,31,2),move(31,32,2),move(32,1,8)]
        copycat=copy.deepcopy(chain)
        for i,s in enumerate(copycat):
            s.update(sid=str(22+i),psid='22',blb=876,bl=877)
        with self.assertRaisesRegex(CaptureGap,'盘面序列'):
            compare_boards([*chain,move(1,1,3)],[move(1,1,4),*copycat])
        # 同一局中有一张盘面相似并不等于整局重复。
        copycat[-1]['rl'][8]=9
        self.assertEqual(compare_boards(chain,copycat)['shared_round_boards'],0)
        for cut in (chain[:-1],chain[1:]):
            with self.assertRaises(CaptureGap):
                compare_boards(chain,cut)
if __name__=='__main__':
    unittest.main()
