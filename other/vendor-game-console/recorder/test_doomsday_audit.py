"""狂暴少女原盘、转盘和正式转换边界。"""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'converter/lib'))
from doomsday_audit import RULES, TABLE, RuleGap, audit, verify

table = [dict(zip('345', v)) for v in [(100,200,500),(50,100,200),(20,50,100),
         (10,20,40),(10,20,40),(5,10,20),(5,10,20)]]
sources = [dict(sha256=RULES, rules=True), dict(sha256=TABLE, paytable=True)]
board = [7,7,7,5,6,7,7,7,7,6,7,7,7,7,8]
pos = [1,7,10,13]
win = dict(st=1,nst=1,orl=board,rl=board,cs=.02,ml=10,tb=2,tbb=2,
           wp={'7':pos},wpl=pos,sc={'7':4},rwsp={'7':10},sw={'7':2},
           gm=3,gmi=7,grs=[True,True,False,True,False],iwa=[True,False,False],
           twbm=2,tw=6,aw=6,ctw=6,ssaw=6,np=4)
miss = [2,2,2,3,3,3,4,4,4,5,5,5,6,6,6]
loss = dict(win,orl=miss,rl=miss,wp=None,wpl=None,sc=None,rwsp=None,sw=None,
            gm=1,gmi=0,iwa=None,twbm=0,tw=0,aw=0,ctw=0,ssaw=0,np=-2)
compact = dict(win,ist=True,itw=False,irs=False,rc=0,gmi=1)
del compact['sw']


class AuditTests(unittest.TestCase):
    def test_green_marker_five(self):
        from doomsday_audit import observed_multiplier
        from doomsday_generation import compare_observed
        self.assertEqual([observed_multiplier(i,5) for i in (0,1)], [2,20])
        for sample in (win, compact):
            x = dict(sample,gmi=5,gm=2,tw=4,aw=4,ctw=4,ssaw=4,np=2)
            self.assertEqual(audit([x],table)['final_wheels'], [1,0,0])
            compare_observed(x,table)
            with self.assertRaises(RuleGap):
                audit([dict(sample,gmi=5)],table)
            with self.assertRaises(RuleGap):
                compare_observed(dict(sample,gmi=5),table)

    def test_marker_six_by_level_and_evidence_counts(self):
        from doomsday_generation import compare_observed
        green = dict(win,gmi=6,gm=5,tw=10,aw=10,ctw=10,ssaw=10,np=8)
        purple = dict(compact,gmi=6,gm=10,iwa=[True,True,False],
                      grs=[False,True,True,False,True],tw=20,aw=20,ctw=20,ssaw=20,np=18)
        for x in (green,purple):
            compare_observed(x,table)
        self.assertEqual(audit([purple,green,purple],table)['observed_stops'], [
            dict(level=1,marker=6,multiplier=5,count=1,explicit_trace=1,first_step=2),
            dict(level=2,marker=6,multiplier=10,count=2,explicit_trace=2,first_step=1)])
        for bad in (dict(purple,gm=15,tw=30,aw=30,ctw=30,ssaw=30,np=28),
                    dict(purple,gmi=7)):
            with self.assertRaises(RuleGap):
                audit([bad],table)
            with self.assertRaises(RuleGap):
                compare_observed(bad,table)

    def test_marker_depends_on_final_wheel(self):
        from doomsday_audit import observed_multiplier
        from doomsday_generation import compare_observed
        self.assertEqual([observed_multiplier(i,2) for i in (0,1)], [5,15])
        x = dict(compact,grs=[True,True,True,False,True],iwa=[True,True,False],
                 gm=15,gmi=4,tw=30,aw=30,ctw=30,ssaw=30,np=28)
        self.assertEqual(audit([x],table)['final_wheels'], [0,1,0])
        compare_observed(x,table)
        for bad in [dict(gmi=5),dict(gmi=7),dict(gmi=True),dict(gmi=4.0),
                    dict(gm=20,tw=40,aw=40,ctw=40,ssaw=40,np=38)]:
            with self.assertRaises(RuleGap):
                audit([dict(x,**bad)],table)
        with self.assertRaises(RuleGap):
            compare_observed(dict(x,gmi=5),table)

    def test_second_wheel_marker_five(self):
        x = dict(compact, grs=[True,True,False,True,True], iwa=[True,True,False],
                 gm=20, gmi=5, tw=40, aw=40, ctw=40, ssaw=40, np=38)
        self.assertEqual(audit([x], table)['final_wheels'], [0,1,0])
        for bad in [dict(gmi=4), dict(iwa=[True,False,False]), dict(tw=39),
                    dict(gm=15,tw=30,aw=30,ctw=30,ssaw=30,np=28)]:
            with self.assertRaises(RuleGap):
                audit([dict(x,**bad)], table)

    def test_wheel(self):
        up = dict(win,gm=15,gmi=2,iwa=[True,True,False],tw=30,aw=30,ctw=30,ssaw=30,np=28)
        plain = dict(win,gm=1,gmi=0,grs=[False]*5,iwa=None,tw=2,aw=2,ctw=2,ssaw=2,np=0)
        result = audit([win,compact,loss,up,plain],table)
        self.assertEqual(result['upgraded_rounds'],1)
        self.assertEqual(result['final_wheels'],[2,1,0])

    def test_invalid(self):
        for change in [dict(gm=7),dict(gmi=True),dict(tw=2),dict(wpl=[True,7,10,13]),
                       dict(rl=miss),dict(nst=2),dict(iwa=[False,True,False]),dict(np=6)]:
            with self.subTest(change=change), self.assertRaises(RuleGap):
                audit([dict(win,**change)],table)
        with self.assertRaises(RuleGap):
            audit([dict(compact,ist=False)],table)
        with self.assertRaises(RuleGap):
            audit([{k:v for k,v in win.items() if k!='sw'}],table)

    def test_no_generation_acceptance(self):
        for samples,refs,eligible in [([win,loss],sources,True),([loss],sources,False),
                                      ([win,loss],sources[:1],False)]:
            out = dict(holdout_paid_steps=1,holdout_zero_steps=1)
            with self.assertRaises(RuleGap):
                verify(out,[loss]+samples,1,[table],refs)
            self.assertEqual(out.get('failure_code')=='verified_payout_missing_generator',eligible)

class GenerationTests(unittest.TestCase):
    def test_every_route_including_maximum(self):
        from doomsday_generation import settle
        from doomsday_audit import WHEELS
        for start in range(3):
            for end in range(start,3):
                for multiplier in WHEELS[end]:
                    result = settle([2]*15,[True]*(3+start)+[False]*(2-start),.02,10,table,
                                    lambda level, options: 'up' if level < end else multiplier)
                    self.assertEqual(result['route'],[(i,'up') for i in range(start,end)]+[(end,multiplier)])
                    self.assertEqual(result['total'],100*multiplier)
                    self.assertEqual(result['maximum'],multiplier == 100)
                    self.assertEqual(result['net'],100*multiplier-2)

    def test_no_win_no_wheel_and_impossible_paths(self):
        from doomsday_generation import settle,compare_observed
        self.assertEqual(settle(miss,[True]*5,.02,10,table,None)['net'],-2)
        self.assertEqual(settle(board,[False]*5,.02,10,table,None)['total'],2)
        for value in ('up',True,3,100.0):
            with self.assertRaises(RuleGap):
                settle(board,[True]*5,.02,10,table,lambda *_:value)
        for change in [dict(tw=9),dict(grs=[True]*5),dict(iwa=[False]*3)]:
            with self.assertRaises(RuleGap):
                compare_observed(dict(win,**change),table)

    def test_training_isolated_and_reproducible(self):
        from doomsday_generation import probe,generate,reels
        from random import Random
        model = reels([win,loss])
        result = generate(model,.02,10,table,Random(4))
        self.assertEqual(result,generate(model,.02,10,table,Random(4)))
        self.assertEqual(generate(reels([loss]),.02,10,table,Random(5))['board'],miss)
        self.assertGreater(probe([win,loss],[compact],table)['distinct_unseen_boards'],0)
        self.assertEqual(probe([loss],[win],table)['wins'],0)

    def test_missing_trace_only_when_unique_and_compact(self):
        from doomsday_generation import compare_observed
        x = dict(compact,gm=2,gmi=0,tw=4,ctw=4,aw=4,ssaw=4,np=2)
        del x['iwa']
        self.assertEqual(audit([x],table)['inferred_final_wheels'],1)
        compare_observed(x,table)
        self.assertNotIn('iwa',x)
        ambiguous = dict(x,gm=10,tw=20,ctw=20,aw=20,ssaw=20,np=18)
        for bad in (ambiguous,dict(x,iwa=None),dict(x,ist=False),dict(x,rc=1),
                    dict(x,grs=[True]*4+[False]),dict(x,tw=5)):
            with self.assertRaises(RuleGap):
                audit([bad],table)
        self.assertEqual(audit([dict(ambiguous,iwa=[True,True,False])],table)['final_wheels'],[0,1,0])
