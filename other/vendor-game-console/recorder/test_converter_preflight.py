"""核对转换前的规则缺项和留出集边界。"""
import sys
import unittest
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"converter/lib"))
from compile_engine import read_rules, report_branch_gaps, required_branch_gaps, scalar_symbol_values, symbol_paytable_gap, training_boundary
from offline_samples import _spin, _read_rounds, _settled_moon_entry, SampleReplay
from collections import Counter


class RulePreflightTests(unittest.TestCase):
    def test_fireworks_sticky_and_double(self):
        import subprocess
        engine=Path(__file__).resolve().parents[1]/"converter/lib/typescript"
        subprocess.run(["node","--input-type=module","-e", """
          import assert from 'node:assert/strict';
          import {registerHooks} from 'node:module';
          registerHooks({resolve(s,c,next){return next(s==='./symbol_common.js'?'./symbol_common.ts':s,c)}});
          const {calculateCaptured:step}=await import('./wild_fireworks.ts');
          const m={flags:{},win_thresholds:[5,20,35,50],paytable:{4:{3:10}}};
          const bet={coin_minor:1,level:10},orl=[5,4,5,6,6,7,8,9,0,0,6,7,8,9,10,9,4,9,10,6];
          const prev={st:1,nst:21,aw:0,fs:{s:10,ts:10,swp:null,aw:0,lwa:0}};
          const s=step(m,prev,{orl,baf:{wa:[0,0,6,0,0]}},bet);
          assert.deepEqual(s.fs.swp,[9,10,11]);assert.deepEqual(s.baf.iwp,[8,9]);
          assert.throws(()=>step(m,s,{orl},bet));
          const next=s.rl.slice();next[5]=4;
          const win=step(m,s,{orl:next},bet);
          assert.equal(win.tw,6);assert.equal(win.lw['4'],3);assert.equal(win.nst,22);
          const end=step(m,win,{rns:[[7],[9],[0,0,0],[],[]]},bet);
          assert.equal(end.baf.wa[2],3);assert.equal(end.fs.s,8);assert.equal(end.fs.aw,6);
          assert.throws(()=>step(m,win,{rns:[[7],[9],[3,0,0],[],[]]},bet));
        """],cwd=engine,check=True)

    def test_macau_gold_before_wild(self):
        import subprocess
        engine=Path(__file__).resolve().parents[1]/"converter/lib/typescript"
        subprocess.run(["node","--input-type=module","-e", """
          import assert from 'node:assert/strict';
          import {registerHooks} from 'node:module';
          registerHooks({resolve(s,c,next){return next(s==='./symbol_common.js'?'./symbol_common.ts':s,c)}});
          const {calculateCaptured:step}=await import('./dreams_macau.ts');
          const sc={"orl": [9, 2, 6, 6, 5, 12, 12, 6, 6, 11, 0, 11, 9, 8, 8, 11, 11, 3, 3, 8, 11, 5, 5, 5, 5, 4, 4, 7, 7, 7], "trl": [3, 8, 3, 3], "esb": {"1": [7, 8], "2": [13, 14], "4": [15, 16], "5": [17, 18], "6": [21, 22, 23]}, "ebb": {"1": {"bt": 1, "lp": 8, "ls": 1, "fp": 7}, "2": {"bt": 1, "lp": 14, "ls": 1, "fp": 13}, "4": {"bt": 1, "lp": 16, "ls": 1, "fp": 15}, "5": {"bt": 1, "lp": 18, "ls": 2, "fp": 17}, "6": {"bt": 2, "lp": 23, "ls": 1, "fp": 21}}};
          const m={flags:{},win_thresholds:[5,20,35,50],paytable:{6:{3:6}}};
          const play=()=>step(m,null,sc,{coin_minor:1,level:10});
          const s=play();
          assert.equal(s.tw,1.2);assert.deepEqual(s.wbwp,[1]);
          assert.equal(s.orl[7],6);assert.equal(s.rl[7],0);assert.equal(s.eb[1].ls,2);
          sc.ebb[1].lp=9;assert.throws(play);
        """],cwd=engine,check=True)

    def test_clover_reveal_and_payout(self):
        import subprocess
        engine=Path(__file__).resolve().parents[1]/"converter/lib/typescript"
        subprocess.run(["node","--input-type=module","-e", """
          import assert from 'node:assert/strict';
          import {registerHooks} from 'node:module';
          registerHooks({resolve(s,c,next){return next(s==='./symbol_common.js'?'./symbol_common.ts':s,c)}});
          const {calculateCaptured:step}=await import('./lucky_clover.ts');
          const m={flags:{},win_thresholds:[5,20,35,50],paytable:{10:{8:2},8:{8:5}}};
          const bet={coin_minor:1,level:10};
          const orl=[10,2,4,4,6,11,10,10,9,9,8,10,10,11,11,8,8,9,7,11,10,11,11,8,6,10,10,3,5,7];
          const rns=[[3,3,8,9],[4,11,11],[8,7,7],[7,7,11,11,6],[8,9,33,33],[2,33,5]];
          const start=step(m,null,{orl},bet);
          assert.equal(start.nst,4);assert.equal(start.tw,0);
          const end=step(m,start,{rns,mf:{22:8},gm:99,tw:888},bet);
          assert.equal(end.gm,8);assert.equal(end.tw,4);assert.equal(end.nst,1);
          assert.deepEqual(end.usf,{23:[10,9],26:[9,8]});
          for(const mf of [{22:21},{19:8}])assert.throws(()=>step(m,start,{rns,mf},bet));
          assert.throws(()=>step(m,start,{rns:rns.slice(1),mf:{22:8}},bet));
        """],cwd=engine,check=True)

    def test_anubis_delayed_multiplier_and_reversed_refill(self):
        import subprocess
        engine=Path(__file__).resolve().parents[1]/"converter/lib/typescript"
        subprocess.run(["node","--input-type=module","-e", """
          import assert from 'node:assert/strict';
          import {registerHooks} from 'node:module';
          registerHooks({resolve(s,c,next){return next(s==='./symbol_common.js'?'./symbol_common.ts':s,c)}});
          const {calculateCaptured:step}=await import('./anubis_wrath.ts');
          const m={flags:{},win_thresholds:[5,20,35,50],paytable:{4:{3:10}}};
          const bet={coin_minor:1,level:10}, ttmrl=[8,3,3,3,10];
          const orl=[12,4,4,8,6,9,4,7,12,2,11,4,8,9,7,9,5,5,11,5];
          const prev={st:21,nst:21,gm:7,pgm:3,aw:0,fs:{s:2,ts:15,aw:0}};
          const win=step(m,prev,{orl,ttmrl},bet);
          assert.equal(win.tw,0);assert.equal(win.ctw,2);assert.equal(win.nst,22);
          assert.equal(win.pgm,3);
          const end=step(m,win,{rns:{0:[7,8],1:[7],2:[9]}},bet);
          assert.deepEqual(end.rl.slice(0,4),[8,7,12,8]);
          assert.equal(end.tw,20);assert.equal(end.fs.aw,20);assert.equal(end.gm,10);
          assert.equal(end.pgm,7);assert.equal(end.fs.s,1);
          const noHit=step(m,end,{orl:orl.map(n=>n===2?6:n),ttmrl},bet);
          const last=step(m,noHit,{rns:{0:[7,8],1:[7],2:[9]}},bet);
          assert.equal(last.tw,2);assert.equal(last.aw,22);assert.equal(last.nst,1);
          // 付费连消末步触发免费局，触发奖只计入整局累计。
          const paid=step(m,null,{orl:orl.map((v,i)=>[0,4,8].includes(i)?1:v),ttmrl},bet);
          const trigger=step(m,paid,{rns:{0:[7,8],1:[7],2:[9]}},bet);
          assert.equal(trigger.nst,21);assert.ok(trigger.tw>0);
          assert.equal(trigger.aw,trigger.tw);assert.equal(trigger.fs.aw,0);
          assert.throws(()=>step(m,win,{rns:{0:[7],1:[7],2:[9]}},bet));
        """],cwd=engine,check=True)

    def test_halloween_carries_only_free_wilds_and_validates_destinations(self):
        import subprocess
        engine=Path(__file__).resolve().parents[1]/"converter/lib/typescript"
        subprocess.run(["node","--input-type=module","-e", """
          import assert from 'node:assert/strict';
          import {registerHooks} from 'node:module';
          registerHooks({resolve(s,c,next){return next(s==='./symbol_common.js'?'./symbol_common.ts':s,c)}});
          const {calculateCaptured:step}=await import('./hallow_win.ts');
          const m={lines:[[0,4,8,12,16]],flags:{},paytable:{2:{3:40}},win_thresholds:[2.5,5,15,35]};
          const bet={coin_minor:1,level:1},board=Array(20).fill(8);
          const paid=board.slice();for(const p of [1,5,9])paid[p]=1;paid[7]=0;
          const a=step(m,null,{orl:paid},bet);
          assert.equal(a.bns.s,8);
          const b=step(m,a,{orl:[0,...board.slice(1)],bns:{wm:{}}},bet);
          assert.equal(b.rl[7],8);
          assert.throws(()=>step(m,b,{orl:board,bns:{wm:{}}},bet),/Wild/);
          const c=step(m,b,{orl:board,bns:{wm:{0:19}}},bet);
          assert.equal(c.rl[19],0);assert.equal(c.bns.s,6);
          const sr={0:2,4:2,8:2,9:2,10:2};
          assert.equal(step(m,null,{orl:board,mhf:{sr}},bet).tw,.4);
          assert.throws(()=>step(m,null,{orl:paid,mhf:{sr}},bet),/小幽灵/);
        """],cwd=engine,check=True)

    def test_irish_frame_turns_gold_then_splits_before_gravity(self):
        import subprocess
        engine=Path(__file__).resolve().parents[1]/"converter/lib/typescript"
        subprocess.run(["node","--input-type=module","-e", """
          import assert from 'node:assert/strict';
          import {registerHooks} from 'node:module';
          registerHooks({resolve(s,c,next){return next(s==='./symbol_common.js'?'./symbol_common.ts':s,c)}});
          const {calculateCaptured:step}=await import('./leprechaun_riches.ts');
          const m={flags:{},paytable:{2:{3:10}},win_thresholds:[5,20,35,50]};
          const bet={coin_minor:1,level:1};
          const orl=Array(36).fill(5);
          for(const p of [0,6,7,12])orl[p]=2;
          const a=step(m,null,{orl,ebb:{1:{fp:6,lp:7,bt:1,ls:2}}},bet);
          assert.equal(a.tw,.1);
          assert.equal(a.eb[1].ls,1);
          assert.deepEqual(a.ptbr,[0,12]);
          const next=ns=>({rs:{rns:[[2],[],[2],[],[],[]],esst:{1:{ns}}}});
          assert.throws(()=>step(m,a,next(0),bet),/银框/);
          const b=step(m,a,next(2),bet);
          assert.deepEqual(b.rl.slice(6,8),[0,0]);
          assert.deepEqual(b.eb,{});
          const c=step(m,b,next(2),bet);
          assert.equal(c.snww[2],2);
          assert.equal(c.tw,.2);
          assert.equal(c.rs.bweb[1].ls,0);
          assert.deepEqual(c.ptbr,[0,6,7,12]);
          assert.throws(()=>step(m,c,next(2),bet),/补位/);
        """],cwd=engine,check=True)

    def test_fish_prawn_ways_and_unknown_wild(self):
        from fish_prawn_audit import score
        from ways_engine import RuleGap
        rates = {2: {"6": 1}}
        self.assertEqual(score([2] * 28, rates, 1)[1], {"2": 10000})
        with self.assertRaises(RuleGap):
            score([0] * 28, rates, 1)

    def test_fish_free_counter_can_exceed_initial_count(self):
        from pg_json_fields import _fish_free
        step=dict(st=21,nst=1,tb=0,tbb=0,tw=0,aw=61.7,fstc={'21':8,'22':11})
        fs=dict(s=0,ts=3,tsc=8,aw=61.7)
        self.assertTrue(_fish_free(fs,step))
        for change in (dict(s=1),dict(ts=4),dict(tsc=7),dict(aw=62),dict(extra=1)):
            self.assertFalse(_fish_free(dict(fs,**change),step))
        self.assertFalse(_fish_free(fs,dict(step,tb=2)))
        self.assertFalse(_fish_free(fs,dict(step,nst=21)))

    def test_monkey_reward_prefix_is_not_settlement(self):
        from pg_settled_round import monkey_closed_free, warm_free_counts
        game=('monkeys-wild-party','v4')
        steps=[]
        def add(st,nst,left,win=0):
            bet=2 if st==1 else 0
            before=steps[-1]['bl'] if steps else 100
            award=(steps[-1]['aw'] if steps else 0)+win
            fs=dict(ts=8,aw=award)
            if left:
                fs['s']=left
            steps.append(dict(sid=str(len(steps)+1),psid='1',st=st,nst=nst,tw=win,
                              tb=bet,tbb=bet,np=win-bet,blb=before,blab=before-bet,
                              bl=before-bet+win,aw=award,fs=fs))
        add(1,21,8)
        add(21,22,7,1)
        add(22,22,7,2)
        self.assertTrue(monkey_closed_free(steps,ongoing=True))
        self.assertFalse(monkey_closed_free(steps))
        self.assertFalse(monkey_closed_free(steps[:-1]+[dict(steps[-1],fs=dict(ts=8,s=6,aw=3))],ongoing=True))
        add(22,21,7)
        for left in range(6,-1,-1):
            add(21,21 if left else 1,left)
        self.assertTrue(monkey_closed_free(steps))
        self.assertFalse(monkey_closed_free(steps,ongoing=True))
        from pg_settled_round import _monkey_free_accounting
        partial=steps[:3]+steps[4:]
        self.assertFalse(monkey_closed_free(partial))
        self.assertTrue(_monkey_free_accounting(partial,gap_after='3'))
        self.assertFalse(_monkey_free_accounting(partial,gap_after='2'))
        self.assertFalse(_monkey_free_accounting(steps,gap_after='3'))
        for bad in (dict(bl=123),dict(aw=4),dict(psid='2'),dict(nst=22),dict(fs=dict(ts=8,s=1,aw=3))):
            self.assertFalse(_monkey_free_accounting(partial[:-1]+[dict(partial[-1],**bad)],gap_after='3'))
        self.assertEqual(warm_free_counts(steps[-1],game),(8,0,0))
        for bad in (dict(bl=999),dict(np=1),dict(tb=1),dict(nst=22),dict(fs=dict(ts=8,s=1))):
            self.assertIsNone(warm_free_counts(dict(steps[-1],**bad),game))

    def test_hallow_reentry_needs_exact_closed_bonus(self):
        from pg_settled_round import hallow_closed_bonus
        steps=[dict(rl=([1]*3+[5]*17 if not i else [6]*20),sc=0 if i else 3,
                    bns=dict(ts=8,s=8-i,aw=i),st=3 if i else 1,nst=3 if i<8 else 1,
                    tw=int(bool(i)),aw=i,tb=0 if i else 3,tbb=0 if i else 3,
                    blb=10+i-1 if i else 13,blab=10+i-1 if i else 10,bl=10+i,
                    fstc={'3':i} if i else None,sid=str(i+1),cs=.01,ml=10) for i in range(9)]
        self.assertTrue(hallow_closed_bonus(steps))
        self.assertFalse(hallow_closed_bonus(steps[:-1]))
        for change in (dict(bl=99),dict(aw=0),dict(fstc={'3':2}),dict(bns=dict(ts=8,s=6,aw=1)),dict(sid='1')):
            self.assertFalse(hallow_closed_bonus([steps[0],dict(steps[1],**change),*steps[2:]]))

    def test_irish_training_does_not_consume_sole_holdout_win(self):
        import leprechaun_riches as game
        from compile_engine import training_boundary
        plain=dict(st=1,nst=1,tw=0,rs=None)
        win=dict(plain,tw=1)
        free=[dict(plain,nst=21),dict(win,st=21,rs={'esst':{'1':{'ns':4}}})]
        steps=[plain,win]*5+free+[plain]
        def split():
            return training_boundary(steps,[i for i,s in enumerate(steps) if s['st']==1],game)
        self.assertTrue(game.training_gaps(steps[:split()]))
        steps.extend([win,plain])
        self.assertFalse(game.training_gaps(steps[:split()]))
        self.assertEqual({0,1},{s['tw'] for s in steps[split():]})

    def test_irish_cascade_opens_free_round(self):
        from pg_settled_round import warm_free_counts
        game=('leprechaun-riches','v2')
        start=dict(st=4,nst=21,rl=[1]*5+[3]*31,tb=0,tbb=0,tw=0,
                   fs=dict(s=17,ts=17,nosa=17,aw=0,m=1,nm=1))
        self.assertEqual(warm_free_counts(start,game),(17,17,17))
        self.assertIsNone(warm_free_counts(dict(start,rl=[1]*4+[3]*32),game))
        self.assertIsNone(warm_free_counts(dict(start,tb=2,tbb=2),game))
        self.assertIsNone(warm_free_counts(start,('leprechaun-riches','v4')))
        end=dict(start,st=21,nst=1,fs=dict(s=0,ts=17,nosa=0,aw=71.6,m=8,nm=8))
        self.assertEqual(warm_free_counts(end,game),(17,0,0))
        self.assertIsNone(warm_free_counts(dict(end,fs=dict(end['fs'],s=1)),game))

    def test_bowling_paid_trigger_and_consecutive_free_wins(self):
        import subprocess
        engine=Path(__file__).resolve().parents[1]/"converter/lib/typescript"
        subprocess.run(["node","--input-type=module","-e", """
          import assert from 'node:assert/strict';
          import {registerHooks} from 'node:module';
          registerHooks({resolve:(s,c,next)=>next(s==='./symbol_common.js'?'./symbol_common.ts':s,c)});
          const {calculateCaptured}=await import('./perfect_strike.ts');
          const rules={lines:[[0,3,6]],paytable:{3:{3:5}},win_thresholds:[5,20,35,50]};
          const roll=(prev,hit)=>calculateCaptured(rules,prev,{
            itfs:!prev,fs:{mrl:[2,5,5,2,10]},orl:[3,4,5,3,4,5,hit?3:4,4,5]
          },{coin_minor:10,level:1});
          const a=roll(null,true),b=roll(a,true),c=roll(b,false),d=roll(c,true);
          assert.equal(a.aw,2.5);assert.equal(a.fs.aw,undefined);
          assert.equal(b.aw,5);assert.equal(b.fs.aw,2.5);assert.equal(b.cwc,2);
          assert.equal(c.cwc,undefined);assert.equal(d.cwc,1);assert.equal(d.fs.aw,5);
        """],cwd=engine,check=True,timeout=30)

    def test_touch_generator_and_capture_checks(self):
        import subprocess
        from symbol_touch import generate
        from emitter import ENGINE_MODULES
        # 构造独立测试盘面，不作为原站回执。对照 Python 检查连消、金框和免费重触发。
        pool = [[i, marked, weight] for i in range(2, 9)
                for marked, weight in ((False, 40), (True, 5))] + [[1, False, 10]]
        model = dict(family="gold-cluster-cascade", implementation="symbol_touch",
                     width=5, height=5, min_cluster=5, min_gold=3, wild=0, scatter=1,
                     free_trigger=3, free_start=8, extra_scatter=2, base_bet=20, retrigger=2,
                     retrigger_spins={str(i):4 for i in range(2,26)}, coins=[.1], levels=[1],
                     thresholds=[5,20,35,50], paytable={str(i):{str(n):n for n in range(5,26)} for i in range(2,9)},
                     weights={k:[pool]*5 for k in ("ordinary","free","ordinary_drop","free_drop")})
        self.assertEqual(ENGINE_MODULES[model["family"]], model["implementation"])
        rounds = [generate(model, i, .1, 1) for i in range(200)]
        steps = [s for chain in rounds for s in chain]
        self.assertTrue(any(s.get("fs",{}).get("as") for s in steps))
        self.assertTrue(any(s.get("cwsp") for s in steps))
        self.assertTrue(any(s.get("cgsp") for s in steps))
        validator = Path(__file__).resolve().parents[1]/"converter/lib/typescript/verify-rules.mjs"
        def check():
            run = subprocess.run(["node",str(validator),"--stdin"], text=True, encoding="utf8",
                input=json.dumps(dict(model=model,steps=steps,split=sum(map(len,rounds[:150])))),
                capture_output=True,timeout=60)
            self.assertIn(run.returncode,(0,1),run.stderr)
            self.assertTrue(run.stdout,run.stderr)
            return json.loads(run.stdout)
        for step in steps:
            if "gsp" in step:
                step["gsp"].reverse()
        good = check()
        self.assertTrue(good["passed"],good["mismatches"][:2])
        self.assertIn("free",good["examples"])
        self.assertFalse(good["rule_gaps"])
        steps[-1]["tw"] += 1
        moved = next(s for s in steps if s.get("cgsp"))
        moved["cgsp"][0].reverse()
        bad = check()
        self.assertFalse(bad["passed"])
        self.assertEqual({k for row in bad["mismatches"] for k in row["fields"]},{"tw","cgsp"})

    def test_zombie_wheel_requires_actual_reveal_and_closed_feature(self):
        import zombie_blasters as z
        from compile_engine import required_branch_gaps
        ordinary=[dict(st=1,nst=1)]
        self.assertEqual(len(required_branch_gaps(z,ordinary)),3)
        sample=ordinary+[dict(st=22,nst=21,swv=8,ctgm=8,gm=8),
                         dict(st=22,nst=1,ctgm=2,gm=10)]
        self.assertFalse(required_branch_gaps(z,sample))
        self.assertFalse(z.matches(('zombie-blasters','v2'),''))
        self.assertEqual(len(z.WHEEL),24)

    def test_bowling_requires_both_refills_before_holdout(self):
        import perfect_strike
        from compile_engine import required_branch_gaps
        rows=[dict(st=4,nst=1,rns=[[10],[],[]]),dict(st=21,nst=1)]
        self.assertTrue(any('补入奖杯' in g for g in required_branch_gaps(perfect_strike,rows)))
        self.assertFalse(required_branch_gaps(perfect_strike,rows+[dict(st=4,nst=1,rns=[[],[2],[]])]))

    def test_anubis_and_macau_warm_feature_boundaries(self):
        from pg_settled_round import warm_free_counts
        for slug,size,sc,fs in [('anubis-wrath',20,3,{'as':0}),
                               ('dreams-of-macau',30,4,{'nosa':15,'m':1,'nm':1})]:
            game=(slug,'v2')
            h=dict(st=1,nst=21,sid='1',psid='1',tb=2,tbb=2,tw=0,sc=sc,rl=[1]*sc+[3]*(size-sc),
                   fs=dict(fs,s=15,ts=15,aw=0))
            self.assertEqual(warm_free_counts(h,game)[:2],(15,15))
            self.assertIsNone(warm_free_counts(dict(h,psid='8'),game))
            self.assertIsNone(warm_free_counts(dict(h,fs=dict(h['fs'],s=14)),game))
            self.assertIsNone(warm_free_counts(h,(slug,'v4')))
            end=dict(h,st=21,nst=1,sid='2',tb=0,tbb=0,fs=dict(h['fs'],s=0))
            if sc==4:
                end['fs']['nosa']=0
            self.assertEqual(warm_free_counts(end,game),(15,0,0))
            self.assertIsNone(warm_free_counts(dict(end,tb=2),game))

    def test_clover_paid_trigger_and_unpaid_continuation_are_distinct(self):
        from pg_settled_round import warm_free_counts
        game = ('lucky-clover-riches','v2')
        start = dict(st=1,nst=21,tb=2,tbb=2,sid='1',psid='1',rl=[2]*30,
                     fs={'s':15,'ts':15,'as':0,'aw':0})
        step = dict(start,st=21,tb=0,tbb=0,sid='2',fs=dict(start['fs'],s=14))
        self.assertEqual(warm_free_counts(start,game),(15,15,0))
        self.assertEqual(warm_free_counts(step,game),(15,14,0))
        self.assertIsNone(warm_free_counts(start,('other','v2')))
        for bad in (dict(start,psid='9'),dict(start,tb=0),dict(step,tb=2),
                    dict(step,nst=1),dict(step,rl=[2]*29),dict(start,fs=step['fs'])):
            self.assertIsNone(warm_free_counts(bad,game))

    def test_clover_cascade_trigger_checks_scatter_and_no_second_stake(self):
        from pg_settled_round import warm_free_counts
        game=('lucky-clover-riches','v2')
        s=dict(st=4,nst=21,sid='2',psid='1',tb=0,tbb=0,tw=1,sc=3,rl=[1]*3+[8]*27,
               fs={'ts':15,'s':15,'aw':0,'as':0})
        self.assertEqual(warm_free_counts(s,game),(15,15,0))
        for bad in [dict(s,sc=4),dict(s,tb=2),dict(s,sid='1'),dict(s,fs=dict(s['fs'],aw=1)),
                    dict(s,fs=dict(s['fs'],s=14)),dict(s,rl=[8]*30)]:
            self.assertIsNone(warm_free_counts(bad,game))

    def test_midas_sparse_fields_and_held_out_first_wild(self):
        from symbol_touch import matches_midas, training_symbols
        from ways_engine import CaptureGap, RuleGap
        sparse = dict(spin_fields=["orl","rl","wsm"])
        words = ("Gold symbols touching horizontally or vertically "
                 "equal to the number of Wild symbol(s) involved in the win")
        self.assertTrue(matches_midas(sparse, words))
        self.assertFalse(matches_midas(sparse, "touching horizontally or vertically"))
        ordinary = dict(orl=[1,2,2,3,3],rl=[1,2,2,3,3],sc=1)
        changed = dict(ordinary,rl=[1,0,2,3,3])
        with self.assertRaisesRegex(CaptureGap, "建模段还缺金框"):
            training_symbols([ordinary], 2)
        self.assertEqual(training_symbols([ordinary,changed],2),(0,[1],[2,3]))
        for invalid in (dict(changed,rl=[1,0,5,3,3]),dict(changed,sc=4),dict(changed,rl=[1])):
            with self.assertRaises(RuleGap) as error:
                training_symbols([ordinary,invalid],2)
            self.assertNotIsInstance(error.exception,CaptureGap)

    def test_fireworks_hidden_row_and_wild_doubling(self):
        from original_payout_audit import verify
        board=[6,1,3,6,3,6,7,9,0,0,8,9,5,3,9,8,9,10,10,7]
        step=dict(rl=board,st=4,nst=4,cs=.01,ml=10,tb=0,wp={'6':[3,5,9]},
                  lw={'6':.8},lwm=0,snww={'6':1},rwsp={'6':8},ctw=1.6,tw=1.6,sc=0,_wallet_ok=False)
        tables=[[{'3':8,'4':15,'5':50} for _ in range(9)]]
        rows=verify('wild-fireworks',[step,dict(step,lwm={'6':1.6}),dict(step,tw=.8),dict(step,lwm={'6':3})],
                    tables,1,None,None,None)
        self.assertEqual([r['differences'] for r in rows],[[],[],['tw'],['lwm']])
        self.assertEqual(rows[1]['set'],'holdout')
        self.assertFalse(rows[0]['capture_wallet_matches'])

    def test_symbol_pools_request_only_missing_columns(self):
        from symbol_touch import pools
        from ways_engine import CaptureGap
        rows = [dict(st=st, orl=[1, 2]) for st in (1, 21)]
        rows.extend([dict(st=4, rns=[[3], [4]]), dict(st=22, rns=[[5], []])])
        with self.assertRaisesRegex(CaptureGap, "继续采集免费连消补位第2列$"):
            pools(rows, 2, 1)
        rows[-1]["rns"][1].append(6)
        self.assertEqual(pools(rows, 2, 1)["free_drop"][1], [[6, False, 1]])

    def test_fireworks_free_round_accepts_both_amount_shapes(self):
        from pg_json_fields import read_extension
        game = ('wild-fireworks', 'v2')
        board = {'rl': [1] * 20}
        free = {'s': 3, 'ts': 10, 'aw': 4.8, 'swp': [9, 10, 11]}
        for value in (free, dict(free, lwa=0), dict(free, swp=None), dict(free, s=0, swp=[])):
            self.assertEqual(read_extension(game, 'fs', value, board), ('fs', value))
        for change in (dict(lwa=-1), dict(swp=[20]), dict(swp=[9, 9]), dict(s=11), dict(unknown=0)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                read_extension(game, 'fs', dict(free, **change), board)

    def test_candy_column_ranges_accept_printed_spacing_but_not_overlapping_counts(self):
        from compile_engine import column_paytable
        from ways_engine import RuleGap
        section = {'core': {'key': ['36', '30 ~ 35']}, 'content': [{'value': ['2500', '1500']}]}
        table, = column_paytable(section)
        self.assertEqual(table, {**{str(i):1500 for i in range(30,36)}, '36':2500})
        for invalid in ('3 0 ~ 35', '30 ~ 36', '35 ~ 30'):
            with self.subTest(invalid=invalid), self.assertRaises(RuleGap):
                column_paytable({**section, 'core': {'key':['36', invalid]}})

    def test_zombie_right_marker_survives_last_cascade(self):
        from pg_json_fields import read_extension
        game = ('zombie-outbreak', 'v2')
        for st, nst, left, right in ((1,4,0,0), (4,4,0,1), (4,1,1,2)):
            si = dict(rl=[0]*22, st=st, nst=nst, lml=left)
            self.assertEqual(read_extension(game, 'rml', right, si), ('rml', right))
        for bad in (True, -1, 3, 2.0, '2'):
            with self.subTest(mark=bad), self.assertRaises(ValueError):
                read_extension(game, 'rml', bad, si)

    def test_doomsday_preserves_observed_marks_without_treating_them_as_multipliers(self):
        from pg_json_fields import read_extension
        game = ('doomsday-rampage', 'v2')
        board = dict(rl=[7,7,7,5,6,7,7,7,7,6,7,7,7,7,8], gm=3)
        for mark in (0, 1, 2, 6, 7):
            self.assertEqual(read_extension(game, 'gmi', mark, board), ('gmi', mark))
        self.assertEqual(read_extension(game, 'ist', True, board), ('ist', True))
        with self.assertRaises(ValueError):
            read_extension(game, 'ist', 1, board)
        self.assertEqual(read_extension(game, 'gmi', 8, dict(board, gm=2, ist=True)), ('gmi', 8))
        self.assertEqual(read_extension(game, 'gmi', 3, dict(board, gm=30, iwa=[True]*3)), ('gmi', 3))
        # 同版原窗第 803 行确认编号 4，第 710 行确认编号 5。金额和末级由逐局验算核对。
        for mark, multiplier in ((4,15),(5,20)):
            self.assertEqual(read_extension(game,'gmi',mark,dict(board,gm=multiplier,iwa=[True,True,False])),('gmi',mark))
        for bad in (False, 7.0, '7', -1, 9, '8', 8.0, '3', 3.0, '4', 4.0):
            with self.subTest(mark=bad), self.assertRaises(ValueError):
                read_extension(game, 'gmi', bad, board)
        with self.assertRaises(ValueError):
            read_extension(('butterfly-blossom','v2'), 'gmi', 7, dict(rl=[1]*20))

    def test_butterfly_visible_symbols_must_match_the_same_games_main_board(self):
        from pg_json_fields import read_extension
        game = ('butterfly-blossom','v2')
        si = {'rl':[8,1,2,3]*5}
        visible = [1,2,3]*5
        self.assertEqual(read_extension(game,'rl3x5',visible,si), ('rl3x5',visible))
        self.assertIsNone(read_extension(('emoji-riches','v2'),'rl3x5',visible,si))
        for field, bad in [('rl3x5', [1,3,2]*5), ('gmi',False), ('nswl',[[20,1]])]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                read_extension(game,field,bad,si)

    def test_opera_blue_flag_scores_the_changed_main_and_top_reels(self):
        from pg_adventure_payout import opera
        board=[9,9,9,12,11,2,8,12,11,11,7,7,12,7,11,7,11,11,7,4,5,5,11,7,11,10,10,11,11,11]
        final=board.copy()
        final[12]=final[22]=0
        row=dict(orl=board,rl=final,torl=[5,3,6,8],trl=[5,3,0,8],cs=.01,ml=10,ft=5,
                 esb={'1':[8,9],'2':[10,11],'3':[16,17],'4':[20,21]},
                 oguf={'rwp':{'0':[2],'1':[12,22]}})
        # 同一原包中两枚银框在计奖后变成金框，中奖位置随本次停盘记录。
        row['st']=1
        row['es']=row['esb']
        frames=[(1,2),(2,1),(1,2),(1,2)]
        row['ebb']={k:dict(bt=kind,ls=rank,fp=cells[0],lp=cells[-1])
                    for (k,cells),(kind,rank) in zip(row['esb'].items(),frames)}
        row['eb']={k:dict(frame,ls=1 if k in ('1','3') else frame['ls']) for k,frame in row['ebb'].items()}
        row['ptbr']=[4,12,14,22,24,27,28,29,3,7]
        row['tptbr']=[2]
        fields,award=opera(row,{'11':{'6':4},'12':{'5':3}})
        self.assertEqual((float(award),fields['snww']),(9.9,{'11':24,'12':1}))
        with self.assertRaises(ValueError): opera({**row,'rl':board},{})

    def test_ganesha_free_meter_follows_wild_positions_and_returns_to_paid(self):
        from original_payout_audit import ganesha_free_progress
        opening=dict(st=1,nst=2,rl=[1,2,3]*3+[3]*6,fs={'s':12,'ts':12,'wf':{'wm':2}})
        left,wilds=ganesha_free_progress(opening,0,0)
        for n in range(12):
            board=[2]*15
            if n<3: board[3]=0
            meter={'twc':min(3,n+1),'wm':2 if n<2 else 4,'wc':board.count(0)}
            row=dict(st=2,nst=2 if n<11 else 1,rl=board,fs={'wf':meter,'s':11-n})
            left,wilds=ganesha_free_progress(row,left,wilds)
        self.assertEqual((left,wilds),(0,3))
        with self.assertRaises(ValueError):
            ganesha_free_progress({**row,'fs':{'wf':{'twc':5,'wm':4}}},1,3)

    def test_opera_free_flags_add_spins_in_order_and_increase_cascade_multiplier(self):
        from decimal import Decimal
        from pg_adventure_payout import OperaFreeSpins
        check = OperaFreeSpins()
        board = [1,2,2,2,2] * 4 + [2] * 10
        meter = dict(s=8,ts=8,m=1,sfr=[],npsc=0,rwsc=0,aw=0,twbm=0,sp=None,tsp=None)
        meter['as'] = 0
        raw = dict(st=1,nst=21,sc=4,orl=board,torl=[2]*4,rl=board,trl=[2]*4,fs=meter)
        self.assertEqual(check.settle(raw,Decimal(0)),0)
        board = board.copy()
        board[10:12] = [14,14]
        first = {**raw,'st':21,'nst':21,'ft':8,'rl':board,'es':{'3':[10,11]},
                 'fs':{**meter,'ts':9,'as':1,'rwsc':1,'sp':[10,11],'sfr':[6]}}
        from copy import deepcopy
        with self.assertRaisesRegex(ValueError,'完整旗标'):
            deepcopy(check).settle({**first,'fs':{**first['fs'],'sp':[10]}},Decimal(0))
        self.assertEqual(check.settle(first,Decimal(0)),0)
        blue = {**raw,'st':21,'nst':22,'ft':6,'fs':{**meter,'s':7,'ts':9,'m':2,'twbm':3,'aw':6}}
        self.assertEqual(check.settle(blue,Decimal(3)),6)
        cascade = {**blue,'st':22,'fs':{**blue['fs'],'m':4,'twbm':1,'aw':10}}
        self.assertEqual(check.settle(cascade,Decimal(1)),4)
        with self.assertRaisesRegex(ValueError,'倍率或累计派彩'):
            check.settle({**cascade,'nst':21,'fs':{**cascade['fs'],'m':4}},Decimal(0))

    def test_opera_free_structure_is_scoped_and_flag_evidence_requires_normal_game(self):
        from pg_json_fields import read_extension
        from original_payout_audit import missing_original_features
        meter = dict(s=8,ts=8,m=1,sfr=[],npsc=0,rwsc=0,aw=0,twbm=0,sp=None,tsp=None,osp=None,otsp=None)
        meter['as'] = 0
        board = {'rl':[2]*30,'torl':[4]*4}
        self.assertEqual(read_extension(('opera-dynasty','v2'),'fs',meter,board),('fs',meter))
        for malformed in ({**meter,'tsp':[4]}, {**meter,'sfr':[8]}, {**meter,'npsc':True}):
            with self.assertRaises(ValueError): read_extension(('opera-dynasty','v2'),'fs',malformed,board)
        self.assertIsNone(read_extension(('opera-dynasty','v3'),'fs',meter,board))
        bonus=[dict(st=21,nst=1,ft=i,fs=meter) for i in (4,6)]
        self.assertTrue(missing_original_features('opera-dynasty',bonus))
        normal=[dict(st=1,nst=4,ft=3),dict(st=1,nst=4,ft=5,oguf={'rwp':{'1':[1,2,3]}})]
        from opera_transitions import DUAL_FLAG_TARGET
        self.assertEqual(missing_original_features('opera-dynasty',normal+bonus),[DUAL_FLAG_TARGET])
        dual=dict(st=21,nst=21,ft=8,rl=[13,14],trl=[],fs={**meter,'sp':[0,1],'sfr':[4,6]},psid='one')
        following=[dict(bonus[0],nst=21,psid='one'),dict(bonus[1],psid='one')]
        self.assertFalse(missing_original_features('opera-dynasty',normal+[dual]+following))
        self.assertEqual(missing_original_features('opera-dynasty',normal+[dual]+following[::-1]),[DUAL_FLAG_TARGET])
        self.assertEqual(missing_original_features('opera-dynasty',normal+[dual,following[0],dict(following[1],psid='other')]),[DUAL_FLAG_TARGET])

    def test_missing_proto_zero_cannot_stand_in_for_json_or_a_payout(self):
        from original_payout_audit import matches_payout_field
        self.assertTrue(matches_payout_field({}, "ltw", 0, packed=True))
        self.assertTrue(matches_payout_field({}, "wp", {}, packed=True))
        for key, value in (("ltw", 1), ("wp", {"2": [1]}), ("tw", 0)):
            self.assertFalse(matches_payout_field({}, key, value, packed=True))
        self.assertFalse(matches_payout_field({}, "ltw", 0, packed=False))
        self.assertFalse(matches_payout_field({"ltw": False}, "ltw", 0, packed=True))

    def test_two_scatter_rewards_do_not_prove_player_selected_free_spins(self):
        from original_payout_audit import missing_original_features
        game = "honey-trap-of-diao-chan"
        steps = []
        for stage in (41, 42, 43):
            steps.extend([dict(st=1, nst=stage, rl=[1, 1, 8], fs=None),
                          dict(st=stage, nst=1, rl=[8, 8, 8], fs=None)])
        gaps = missing_original_features(game, steps)
        self.assertEqual(len(gaps), 1)
        self.assertIn("8、10、12", gaps[0])
        for count in (8, 10, 12):
            steps.extend([dict(st=1, nst=21, rl=[1, 1, 1], fs=dict(s=count, ts=count)),
                          dict(st=21, nst=1, rl=[8, 8, 8], fs=dict(s=0, ts=count))])
        self.assertFalse(missing_original_features(game, steps))

    def test_connected_gems_and_sticky_wilds_validate_board_positions(self):
        from pg_adventure_payout import gem_groups, jane
        from ways_engine import RuleGap
        board = [8] * 36
        for cell in (4, 5, 6, 7):
            board[cell] = 3
        self.assertEqual(gem_groups(board), {})
        board[10] = board[11] = 3
        self.assertEqual(gem_groups(board), {"3": [[4, 5, 10, 11]]})
        step = dict(orl=[2]*22, cs=.1, ml=1, nswp=[3])
        with self.assertRaises(RuleGap):
            jane(step, {"2": {"6": 1}}, 2)
        step["orl"][3] = 0
        fields, amount = jane(step, {"2": {"6": 1}}, 2)
        self.assertEqual(fields["gm"], 2)
        self.assertEqual(float(amount), 460.8)

    def test_ended_moon_reward_can_start_a_session_and_open_rewards_cannot(self):
        end = dict(st=21,nst=1,tb=0,tbb=0,fs=dict(s=0,ts=10,aw=19.2))
        for stage in (21,22):
            self.assertTrue(_settled_moon_entry({**end,"st":stage}))
        self.assertTrue(_settled_moon_entry({**end,"st":4,"fs":None}))
        for overrides in ({"nst":21},{"fs":{"s":2,"ts":10}},{"fs":None},{"tbb":3},{"st":4}):
            self.assertFalse(_settled_moon_entry({**end,**overrides}))

    def test_game_extensions_are_version_scoped_and_keep_local_round_references(self):
        gem=('gem-saviour','v2')
        first=dict(sid='91',psid='91',rid=91,st=1,nst=2,cs=.1,ml=1,tb=1,tw=0,blb=8,blab=7,bl=7,rl=[4]*36,
                   hr=dict(bd=12,mhp=150,hp=146,atk=True,hpc=-4,al=True))
        second={**first,'sid':'92','rid':92,'st':2,'tb':0,'blb':7}
        third={**second,'sid':'93','rid':92,'nst':1}
        def rounds(steps):
            return _read_rounds([{'_pg_dt':{'si':s}} for s in steps],Counter(),game=gem)
        group=rounds([first,second,third])
        self.assertEqual([s['_rid_source'] for s in group['0.1/1'][0]],['current','current','previous'])
        self.assertFalse(rounds([first,second,{**third,'rid':90}]))
        self.assertNotIn('rid',group['0.1/1'][0][0])
        path='/game-api/gem-saviour/v2/Spin'
        session=SampleReplay({'rounds':group,'spin_paths':[path],'game_info':{},'fixed':{}})
        emitted=[]
        for _ in range(3):
            status,result=session.response('POST',path,{'id':emitted[-1]['sid'] if emitted else '0','cs':.1,'ml':1})
            self.assertEqual(status,200)
            emitted.append(result['dt']['si'])
        self.assertEqual([s['rid'] for s in emitted],[int(emitted[0]['sid']),int(emitted[1]['sid']),int(emitted[1]['sid'])])
        for bad in ({**first,'hr':{**first['hr'],'atk':1}}, {**first,'rid':-1}):
            with self.assertRaises(ValueError): _spin(bad,game=gem)
        with self.assertRaises(ValueError): _spin(first,game=('gem-saviour','v3'))
        common={k:v for k,v in first.items() if k not in ('rid','hr')}
        jane=('raider-janes-crypt-of-fortune','v2')
        self.assertEqual(_spin({**common,'nswp':[2,12]},game=jane)['nswp'],[2,12])
        for value in ([2,2],[36],[True],['2']):
            with self.assertRaises(ValueError): _spin({**common,'nswp':value},game=jane)
        self.assertEqual(_spin({**common,'ft':0},game=('opera-dynasty','v2'))['ft'],0)
        with self.assertRaises(ValueError): _spin({**common,'ft':True},game=('opera-dynasty','v2'))
        flags={**common,'ft':5,'torl':[5,3,6,8],'oguf':{'rwp':{'0':[2],'1':[12,22]}}}
        self.assertEqual(_spin(flags,game=('opera-dynasty','v2'))['oguf'],flags['oguf'])
        for coords in ({'0':[4]},{'1':[12,12]},{'2':[0]}):
            with self.assertRaises(ValueError):
                _spin({**flags,'oguf':{'rwp':coords}},game=('opera-dynasty','v2'))

    def test_diao_three_character_reward_structures(self):
        base=dict(sid='1',psid='1',st=1,nst=1,rl=[2]*15,cs=1,ml=1,tb=0,tw=0,bl=10,blb=10,blab=10)
        game=('honey-trap-of-diao-chan','v2')
        for stage,name,end in ((41,'dz',{'wm':4,'wp':[8]}),(42,'dc',{'or':[2]*15,'wp':[0,4]}),
                               (43,'lb',{'or':[2]*15,'lbp':[2],'lbp2':[3,5,14]})):
            for opening in (True,False):
                props={k:None for k in end} if opening else end
                rs={'bt':stage-40,'ir':opening,'cf':{**dict.fromkeys(('dz','dc','lb')),name:props}}
                row={**base,'st':1 if opening else stage,'nst':stage if opening else 1,'rs':rs}
                self.assertEqual(_spin(row,game=game)['rs'],rs)
                with self.assertRaises(ValueError): _spin({**row,'rs':{**rs,'bt':0}},game=game)

    def test_original_two_step_state43_keeps_its_board_and_positions(self):
        # 夜戏貂蝉实录中的两种阶段结构。金额与编号使用本测试自己的值。
        rs={"bt":3,"cf":{"dz":None,"lb":{"or":None,"lbp2":None,"lbp":None},"dc":None},"ir":True}
        base=dict(st=1,nst=43,cs=.1,ml=1,tb=3,tw=.4,blb=10,blab=7,bl=7.4,rl=[0]*15,rs=rs)
        self.assertEqual(_spin(base)["rs"],rs)
        end=deepcopy(base)
        end.update(st=43,nst=1,tb=0,tw=0,blb=7.4,blab=7.4,bl=7.4)
        end["rs"]["ir"]=False
        lb=end["rs"]["cf"]["lb"]
        lb.update({"or":[3,2,8,5,6,7,8,2,10,10,7,3,9,6,3],"lbp":[0,11,14]})
        self.assertEqual(_spin(end)["rs"],end["rs"])
        for field,value in (("lbp",[0,15]),("lbp",[0,0]),("or",[1]*14),("lbp2",{}),("unknown",1)):
            with self.subTest(field=field),self.assertRaises(ValueError):
                bad=deepcopy(end)
                bad["rs"]["cf"]["lb"][field]=value
                _spin(bad)
        with self.assertRaises(ValueError):
            _spin({**end,"st":42})

    def test_original_buffalo_scalar_paytable_is_not_length_or_payline_data(self):
        values={"h_cougar":5,"h_wolf":4,"h_horse":3,"h_eagle":3,"l_a":2,"l_k":2,"l_q":2,"l_j":1,"l_10":1,"l_9":1}
        special=[{"icon":{"img_src":["paytable_special_symbols s_"+name]},"desc":{"string":name}} for name in ("scatter","wild")]
        rows=special+[{"icon":{"img_src":["paytable_symbols "+name]},"value":str(n)} for name,n in values.items()]
        section={"id":"symbol_payout_table","type":"topdown_table","content":rows}
        with TemporaryDirectory() as tmp:
            dest=Path(tmp)
            (dest/"menu.json").write_text(json.dumps({"data":[{"segment_content":[section]}]}))
            manifest={"entry":{"path":"/108/index.html"},"assets":[dict(path="/108/c6c47eb601.a02ab.json",file="menu.json",output_bytes=3668,source_sha256="a"*64)]}
            tables,_,sources=read_rules(dest,manifest)
            self.assertEqual(tables,[])
            self.assertEqual(sources[0]["scalar_symbol_values"],[values])
            self.assertTrue(sources[0]["paytable"])
        for malformed in (rows+[rows[-1]],rows+[{"value":"7"}],special+[{"icon":{"img_src":["paytable_symbols a"]},"value":"5x"}]):
            self.assertEqual(scalar_symbol_values({**section,"content":malformed}),{})

    def test_numbered_symbol_tables_stay_with_their_original_segment(self):
        def section(index, pairs):
            return {"id":"symbol_payout_table_"+str(index),"type":"topdown_table",
                    "content":[{"icon":{"img_src":["paytable_symbols "+name]},"value":value} for name,value in pairs]}
        first=section(1,[("h1_ball","25"),("l1_glove","10")])
        second=section(2,[("l5_brownspins","2"),("l6_whitepin","1")])
        with TemporaryDirectory() as tmp:
            dest=Path(tmp)
            def read(parts):
                source=dest/"menu.json"
                source.write_text(json.dumps({"data":[{"segment_id":"symbol_payout","segment_content":parts}]}))
                manifest={"entry":{"path":"/2024510/index.html"},"assets":[dict(path="/2024510/menu.json",file="menu.json",
                    output_bytes=source.stat().st_size,source_sha256="a"*64)]}
                return read_rules(dest,manifest)
            tables,_,sources=read([first,second])
            self.assertFalse(tables)
            self.assertEqual(sources[0]["scalar_symbol_values"],[{"h1_ball":25,"l1_glove":10,"l5_brownspins":2,"l6_whitepin":1}])
            self.assertEqual(sources[0]["scalar_symbol_sections"],[[{"id":first["id"],"symbols":["h1_ball","l1_glove"]},
                                                                  {"id":second["id"],"symbols":["l5_brownspins","l6_whitepin"]}]])
            for parts in ([first],[second,first],[first,section(3,[("l3_towel","5")])],
                          [first,section(2,[("h1_ball","2")])],[first,section(2,[("l3_towel","2x")])]):
                rejected=read(parts)[2]
                self.assertFalse(any(s.get("paytable") for s in rejected))
                self.assertIn("仍待适配",symbol_paytable_gap(rejected))

    def test_scalar_special_icon_and_inline_symbol_alias_keep_real_payout_data(self):
        scalar={"id":"symbol_payout_table","type":"topdown_table","content":[
            {"icon":{"img_src":["paytable_special_symbols"]},"value":"200"},
            {"icon":{"img_src":["paytable_symbols h_ingots"]},"value":"100"}]}
        self.assertEqual(scalar_symbol_values(scalar),{"paytable_special_symbols":200,"h_ingots":100})
        rows=[{"icon":{"img_src":["paytable_symbols_localize s_scatter"]},"desc":{"string":"Scatter"}},
              {"icon":{"img_src":["paytable_symbols_localize s_wild"]},"value":{"table":[{"5":"100"}]}},
              {"icon":{"img_src":["paytable_symbols h1_boat"]},"value":{"table":[{"5":"100"},{"4":"80"},{"3":"60"}]}}]
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def read(segment, content):
                doc={"data":[{"segment_id":segment,"segment_content":[{"id":"symbol_payout","type":"inline_table","content":content}]}]}
                file=root/"symbols.json"
                file.write_text(json.dumps(doc))
                asset=dict(path="/2126622/menu.json",file=file.name,output_bytes=file.stat().st_size,source_sha256="a"*64)
                return read_rules(root,{"entry":{"path":"/2126622/index.html"},"assets":[asset]})
            self.assertEqual(read("symbol_payout",rows)[0],[[{"5":100},{"5":100,"4":80,"3":60}]])
            feature={"icon":{"img_src":["paytable_feature_symbols s_wild_a"]},"desc":{"string":"Wild"}}
            self.assertEqual(read("symbol_payout",[feature,rows[-1]])[0],[[{"5":100,"4":80,"3":60}]])
            self.assertFalse(read("symbol_payout",[{**feature,"value":"5x"},rows[-1]])[0])
            tables,_,sources=read("symbol_payout",rows+[{"value":"unexpected"}])
            self.assertFalse(tables)
            self.assertFalse(sources[0]["paytable"])
            self.assertIn("仍待适配",symbol_paytable_gap(sources))
            self.assertEqual(read("trophy_payout",rows)[2],[])
            self.assertIn("请打开",symbol_paytable_gap([]))

    def test_late_required_feature_keeps_separate_winning_and_zero_samples(self):
        handler = SimpleNamespace(__name__="paired_reel_lines")
        paid = [{"st":1,"tw":i%2} for i in range(10)]
        paid[1]["bf"], paid[2]["lf"], paid[8]["ldf"] = {"bs":1},{"ls":1},{"lph":[1,4]}
        steps = [*paid,{"st":4,"tw":0}]
        split = training_boundary(steps,list(range(10)),handler)
        self.assertEqual(split,9)
        self.assertEqual(required_branch_gaps(handler,steps[:split]),[])
        self.assertEqual([step["tw"] for step in steps[split:]],[1,0])

        # 必需玩法若只出现在最后的独立局，不得把同一局同时用于建模和验算。
        paid[9]["ldf"] = paid[8].pop("ldf")
        split = training_boundary(steps,list(range(10)),handler)
        self.assertIn("Wild",required_branch_gaps(handler,steps[:split])[0])
        self.assertIn(paid[9],steps[split:])

    def test_mask_carnival_requires_both_shifts_retrigger_and_settlement_in_training(self):
        import mask_carnival
        paid = {"st": 1, "nst": 4, "tw": 2}
        shifted = {"st": 4, "nst": 21, "tw": 0}
        free = {"st": 21, "nst": 22, "tw": 3, "fs": {"nosa": 1}}
        closed = {"st": 22, "nst": 1, "tw": 0}
        complete = [paid, shifted, free, closed]
        self.assertEqual(required_branch_gaps(mask_carnival, complete), [])
        for incomplete in (complete[:1] + complete[2:], [*complete[:3], {**closed, "st": 21}],
                           [paid, shifted, {**free, "fs": {"nosa": 0}}, closed],
                           [paid, shifted, free, {**closed, "nst": 21}]):
            with self.subTest(incomplete=incomplete):
                self.assertEqual(len(required_branch_gaps(mask_carnival, incomplete)), 1)
        steps = [{"st": 1, "nst": 1, "tw": 0} for _ in range(10)] + complete
        cut = training_boundary(steps, list(range(11)), mask_carnival)
        self.assertEqual(len(required_branch_gaps(mask_carnival, steps[:cut])), 4)

    def test_only_identified_family_gets_branch_requirements(self):
        steps = [{"st":1,"tw":0}]
        self.assertEqual(required_branch_gaps(None,steps),[])
        self.assertEqual(len(required_branch_gaps(SimpleNamespace(__name__="held_wild_lines"),steps)),2)
        self.assertEqual(training_boundary(steps,[0],None),1)

    def test_holdout_can_locate_a_gap_without_clearing_the_training_gate(self):
        handler = SimpleNamespace(__name__="paired_reel_lines")
        steps = [{"st":1,"bf":True}, {"st":1,"lf":True}]
        output = {}
        messages = report_branch_gaps(handler, steps, 1, [], output)
        training = required_branch_gaps(handler, steps[:1])
        full = required_branch_gaps(handler, steps)
        self.assertEqual(len(messages), len(training))
        self.assertEqual(len(full), 1)
        self.assertEqual(output["branch_sample_evidence"]["missing_in_training"], training)
        self.assertEqual(output["branch_sample_evidence"]["observed_with_holdout"], [training[0]])
        self.assertEqual(output["branch_sample_evidence"]["missing_in_navigation"], full)
        self.assertIn("计入本次导航的留出段后已满足", messages[0])
        self.assertIn("双狮", messages[0])
        self.assertEqual(messages[1:], full)

    def test_unseen_conditions_preserve_missing_evidence_and_original_gate(self):
        handler = SimpleNamespace(__name__="paired_reel_lines")
        steps = [{"st":1},{"st":1}]
        for split in (1,2):
            with self.subTest(split=split):
                output = {}
                missing = required_branch_gaps(handler, steps[:split])
                self.assertEqual(report_branch_gaps(handler, steps, split, [], output), missing)
                self.assertEqual(output["branch_sample_evidence"]["missing_in_navigation"], missing)
                self.assertEqual(output["branch_sample_evidence"]["observed_with_holdout"], [])

    def test_additional_training_remains_valid_and_does_not_use_holdout(self):
        import shaolin_soccer
        steps = [{"st":1,"nst":1},{"st":1,"nst":1}]
        allowed = [{"st":31,"nst":32},{"st":32,"nst":1}]
        self.assertTrue(required_branch_gaps(shaolin_soccer, steps))
        self.assertEqual(report_branch_gaps(shaolin_soccer, steps, 1, allowed, {}), [])
        output = {}
        self.assertTrue(report_branch_gaps(shaolin_soccer, steps, 1, allowed[:1], output))
        self.assertEqual(output["branch_sample_evidence"]["additional_training_steps"], 1)
        self.assertEqual(output["branch_sample_evidence"]["observed_with_holdout"], [])
