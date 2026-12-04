"""欢乐嘉年华固定线与选炮后免费局边界回归。"""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from circus_delight import check_step, line_payouts, lines_from_assets
from ways_engine import CaptureGap, RuleGap


class CircusDelightTest(unittest.TestCase):
    def test_wild_doubles_one_winning_line_once(self):
        step = dict(rl=[2, 3, 4, 0, 3, 4, 0, 3, 4, 5, 3, 4, 6, 3, 4], cs=.1, ml=2)
        fields = line_payouts(step, {"1": [0, 3, 6, 9, 12]}, {"2": {"3": 10}})
        self.assertEqual(fields, {"wp": {"1": [0, 3, 6]}, "rwsp": {"1": 10},
                                  "lwm": {"1": {"wm": 2, "wp": [3, 6]}}, "lw": {"1": Decimal(4)}})

    def test_free_spin_decrements_and_keeps_multiplier(self):
        fs = dict(fsn=8, fsns=[8, 12, 20], fsaw=0, fsmls=[12, 5, 2],
                  fss=8, fsni=0, fssa=0, fsts=8, fsml=5, fsias=True, fsmli=1, fsas=0)
        previous = dict(st=32, nst=2, fs=fs, cs=.1, ml=1, aw=0)
        step = dict(st=2, nst=2, fs=dict(fs, fss=7), rl=[2] * 15, sc=0, tw=0, ctw=0,
                    cs=.1, ml=1, aw=0, _wallet_ok=True)
        self.assertEqual(check_step(step, previous, {}, {}), 0)
        for changes, reason in (({"fss": 6}, "剩余次数"), ({"fsaw": 5}, "免费累计派彩"),
                                ({"fsmli": 0, "fsml": 12}, "选炮结果")):
            with self.subTest(changes=changes):
                broken = deepcopy(step)
                broken["fs"].update(changes)
                with self.assertRaisesRegex(RuleGap, reason):
                    check_step(broken, previous, {}, {})

    def test_unobserved_triggers_and_missing_originals(self):
        fs = dict(fsn=8, fsns=[8, 12, 20], fsaw=0, fsmls=None,
                  fss=0, fsni=0, fssa=0, fsts=0, fsml=0, fsias=True, fsmli=0, fsas=0)
        previous = dict(st=1, nst=31, sc=4, cs=.1, ml=1)
        chosen = dict(st=31, nst=32, sc=4, cs=.1, ml=1, fs=fs)
        with self.assertRaisesRegex(RuleGap, "四、五 Scatter"):
            check_step(chosen, previous, {}, {})
        with self.assertRaisesRegex(CaptureGap, "缺少原版支付线素材"):
            lines_from_assets(Path.cwd(), {"assets":[]})


if __name__ == "__main__":
    unittest.main()

