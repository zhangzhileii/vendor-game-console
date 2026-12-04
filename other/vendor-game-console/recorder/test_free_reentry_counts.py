"""旧免费局只跟踪原奖励，错版、错账和未知加局均不接受。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'converter/lib'))
from pg_settled_round import warm_free_counts


class ReentryTests(unittest.TestCase):
    def test_showdown_zero_fields_and_last_cascade(self):
        game = ('wild-bounty-showdown','v4')
        paid = dict(rl=[1]*3+[2]*21, sc=3, st=1, nst=21, tb=2, tbb=2, tw=0,
                    np=-2, aw=0, blb=12, blab=10, bl=10, sid='1', psid='1', fs={'ts':10,'s':10})
        self.assertEqual(warm_free_counts(paid,game), (10,10,0))
        win = dict(paid,st=21,nst=22,tb=0,tbb=0,tw=4,np=4,aw=4,blb=10,bl=14,
                   sid='2',fs={'ts':10,'aw':4})
        self.assertEqual(warm_free_counts(win,game), (10,0,0))
        end = dict(win,st=22,nst=1,tw=0,np=0,blb=14,blab=14,sid='3')
        self.assertEqual(warm_free_counts(end,game), (10,0,0))
        for step in (dict(win,nst=1),dict(end,bl=15),dict(end,fs={'ts':10,'s':1}),
                     dict(paid,sc=4),dict(win,fs={'ts':10,'aw':4,'as':1})):
            self.assertIsNone(warm_free_counts(step,game))

    def test_free_steps(self):
        for gems in (False, True):
            game = ('gemstones-gold' if gems else 'spirited-wonders', 'v2')
            free = {'ts':10, 's':5, 'as':0, 'aw':1}
            if gems:
                free['caw'] = 1
            step = dict(rl=[2]*(30 if gems else 28), st=22, nst=21, tb=0, tbb=0,
                        sid='2', psid='1', blb=10, blab=10, bl=11, tw=1, aw=1, fs=free)
            self.assertEqual(warm_free_counts(step, game), (10,5,0))
            for change in (dict(bl=12), dict(rl=[]), dict(psid='2'), dict(nst=1),
                           dict(fs={**free,'as':1}), dict(fs={**free,'s':10})):
                self.assertIsNone(warm_free_counts(dict(step, **change), game))
