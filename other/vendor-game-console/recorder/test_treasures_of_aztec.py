"""按寻宝黄金城原规则验证顶轴与组合格，仅接受可追溯的同版本规则。"""
from decimal import Decimal
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from treasures_of_aztec import RULES, TABLE, calculate, preflight
from ways_engine import CaptureGap, RuleGap


class AztecTests(unittest.TestCase):
    def test_top_reel_and_group_are_single_ways_units(self):
        board = [2, 2, 4, 4, 4] + [3] * 5 + [5] * 5 + [6] * 5 + [7] * 5 + [8] * 5
        step = dict(orl=board, torl=[2, 2, 8, 9], esb={"1": [0, 1]}, cs=.25, ml=2)
        outcome = calculate(step, {"2": {"3": 5}}, 2)
        self.assertEqual((outcome["wp"], outcome["bwp"], outcome["twp"]),
                         ({"2": [0, 1]}, {"2": [[0, 1]]}, {"2": [0, 1]}))
        self.assertEqual(outcome["snww"], {"2": 1})
        self.assertEqual((outcome["lw"], outcome["tw"]), ({"2": 2.5}, Decimal(5)))
        step["esb"]["1"] = [4, 5]
        with self.assertRaisesRegex(RuleGap, "跨列"):
            calculate(step, {"2": {"3": 5}}, 2)

    def test_original_rules_and_paytable_version(self):
        refs = [dict(path=RULES[0], sha256=RULES[1], rules=True)]
        with self.assertRaisesRegex(CaptureGap, "符号赔付表"):
            preflight([], 0, {"rule_sources": refs}, [], {})
        refs.append(dict(path=TABLE[0], sha256="0" * 64, paytable=True))
        with self.assertRaisesRegex(RuleGap, "版本已变"):
            preflight([], 0, {"rule_sources": refs}, [], {})

    def test_payout_audit_never_issues_a_generator(self):
        refs = [dict(path=RULES[0], sha256=RULES[1], rules=True),
                dict(path=TABLE[0], sha256=TABLE[1], paytable=True)]
        board = [symbol for symbol in range(2, 8) for _ in range(5)]
        step = dict(orl=board, rl=board, torl=[10] * 4, cs=.25, ml=1, st=1, nst=1, tb=1,
                    sc=0, nowpr=[5, 6, 6, 6, 6, 5], now=32400, tw=0, ctw=0, aw=0, gml=1, _wallet_ok=True)
        rounds = dict(counts={}, unique_steps=1, rounds=[dict(closed=True)])
        output = {"rule_sources": refs}
        tables = [[{"3": 1}] * 11]
        with self.assertRaisesRegex(RuleGap, "仍需独立生成新盘"):
            preflight([step], 1, output, tables, rounds)
        self.assertEqual(output["verified_steps"], 1)
        step["tw"] = 1
        with self.assertRaisesRegex(RuleGap, "tw"):
            preflight([step], 1, output, tables, rounds)
        self.assertEqual(output["verified_steps"], 0)


if __name__ == "__main__":
    unittest.main()

