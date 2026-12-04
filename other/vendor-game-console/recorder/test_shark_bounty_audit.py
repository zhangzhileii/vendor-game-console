"""只测试原盘核算，模拟盘面不作实收证据。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from original_payout_audit import verify
from ways_engine import RuleGap


class Payout(unittest.TestCase):
    def check(self, steps):
        tables = [[{str(n): 3 for n in range(7, 31)} for _ in range(8)]]
        return verify("shark-bounty", steps, tables, 1, None, None, [])

    def test_win_then_collect(self):
        first = dict(st=1, nst=4, tb=2, cs=.01, ml=10, ctbb=2, sc=0,
                     rl=[10]*7 + [3,4,5,6,7,8,9]*3 + [3,4], wp={"10":list(range(7))},
                     wpl=list(range(7)), wsc={"10":7}, rwsp={"10":3}, sw={"10":.3},
                     icp=False, tw=.3, ctw=.3, aw=.3, _wallet_ok=None)
        end = dict(st=4, nst=1, tb=0, cs=.01, ml=10, ctbb=2, sc=0,
                   rl=[16,50]+[3,4,5,6,7,8,9]*4, fmf={"0":{"s":16,"mv":15}},
                   icp=True, tw=30, ctw=30, aw=30.3, _wallet_ok=None)
        # 第 556 行确认二号符号七格按首行 20 倍计奖，新增标记面值另计。
        tables = [[{str(n): rate for n in range(7, 31)} for rate in [20]+[3]*7]]
        fish = dict(first, rl=[2]*7+first["rl"][7:], wp={"2":list(range(7))}, wsc={"2":7},
                    rwsp={"2":20}, sw={"2":2}, tw=2, ctw=2, aw=2)
        fish_end = dict(end, rl=[15,50]+end["rl"][2:], fmf={"0":{"s":15,"mv":2}},
                        tw=4, ctw=4, aw=6)
        fish_rows = verify("shark-bounty", [fish, fish_end], tables, 1, None, None, [])
        self.assertFalse(any(row["differences"] for row in fish_rows))
        tables[0][0]["9"] = 50
        nine = dict(fish,rl=[2]*9+first["rl"][9:],wp={"2":list(range(9))},wpl=list(range(9)),
                    wsc={"2":9},rwsp={"2":50},sw={"2":1},tw=5,ctw=5,aw=5)
        def check_nine(**changes):
            return verify("shark-bounty",[dict(nine,**changes),dict(fish_end,aw=9)],tables,1,None,None,[])[0]
        self.assertFalse(check_nine()["differences"])
        self.assertEqual(check_nine()["symbol_wire_observation"]["paytable_amount"],5)
        for value in (5, True, 0):
            self.assertIn("sw",check_nine(sw={"2":value})["differences"])
        self.assertIn("tw",check_nine(tw=1)["differences"])
        self.assertIn("sw",check_nine(cs=.02,ml=5)["differences"])
        rows = self.check([first, end])
        self.assertEqual([r["differences"] for r in rows], [[], []])
        self.assertEqual(rows[-1]["set"], "holdout")
        self.assertIn("tw", self.check([first, dict(end, tw=29)])[1]["differences"])
        with self.assertRaises(RuleGap):
            self.check([first])
        with self.assertRaises(RuleGap):
            self.check([first, dict(end, fmf={})])


class SharkComparison(unittest.TestCase):
    def test_only_missing_independent_comparison_can_continue(self):
        from shark_bounty_audit import missing_symbol_comparison as missing
        step = dict(st=1,nst=4,wsc={"2":9,"10":10},rwsp={"2":50,"10":5},
                    sw={"2":1,"10":.5},ctbb=2)
        row = dict(differences=["sw"],symbol_amounts=dict(calculated={"2":5,"10":.5}),
                   calculated_win=5.5,captured_win=5.5)
        self.assertTrue(missing([step],[row]))
        for change in (dict(differences=["sw","tw"]),dict(captured_win=1.5),dict(capture_wallet_matches=False)):
            self.assertFalse(missing([step],[dict(row,**change)]))
        self.assertFalse(missing([step,dict(step,wsc={"2":9})],[row,dict(differences=[])]))
        self.assertFalse(missing([dict(step,sw={"2":0})],[row]))
