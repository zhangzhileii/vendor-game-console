import unittest

from fp_protocol_evidence import LIB
from jurassic_kingdom import _shapes, build_model, compile_family
from original_payout_audit import jurassic_free_progress
from ways_engine import CaptureGap, RuleGap


class JurassicProgressTests(unittest.TestCase):
    def test_combined_symbol_requires_its_own_complete_frame(self):
        step = {"orl": [5]*36, "esb": {"1": [0,1]}, "ebb": {"1": {"lp": 1, "bt": 1, "ls": 2}}}
        self.assertEqual(_shapes(step)[0][0], [5,2,1,2])
        for bad in ({"lp": 2, "bt": 1, "ls": 2}, {"bt": 1, "ls": 2}, {"lp": 1, "bt": 1, "ls": 3}):
            with self.subTest(bad=bad), self.assertRaises(RuleGap):
                _shapes(dict(step, ebb={"1": bad}))

    def test_rejects_a_refill_that_cuts_through_a_double_symbol(self):
        start = {"orl": [5]*36, "st": 1, "nst": 4}
        fall = dict(start, st=4, nst=1, esb={"7": [0,1]}, ebb={"7": {"lp": 1, "bt": 1, "ls": 2}},
                    rs={"rns": [[5],[],[],[],[],[]], "rnebk": [[7],[],[],[],[],[]]})
        with self.assertRaisesRegex(RuleGap, "截断"):
            build_model([start, fall], {"mxl": 20}, [])
        with self.assertRaisesRegex(RuleGap, "六列补位记录"):
            build_model([start, dict(fall, rs={})], {"mxl": 20}, [])
        with self.assertRaisesRegex(RuleGap, "新块编号"):
            build_model([start, dict(fall, rs=dict(fall["rs"], rnebk=[[] for _ in range(6)]))], {"mxl": 20}, [])

    def test_holdout_cannot_be_empty_or_start_in_a_falling_step(self):
        steps = [{"st": 1}, {"st": 4}]
        for split in (0, 1, 2):
            with self.subTest(split=split), self.assertRaisesRegex(CaptureGap, "独立留出段"):
                compile_family(steps, {}, [], "", split)

    def test_continuation_and_additional_spin(self):
        rows = [dict(st=4, nst=21, fs=dict(s=8, ts=8))]
        rows.append(dict(st=21, nst=22, fs=dict(s=7, ts=8)))
        rows.append(dict(st=22, nst=21, fs=dict(s=7, ts=8)))
        rows.append(dict(st=21, nst=21, fs={"s":7,"ts":9,"as":1}))
        for count in reversed(range(7)):
            rows.append(dict(st=21, nst=21 if count else 1, fs=dict(s=count, ts=9)))
        self.assertEqual(jurassic_free_progress(rows, packed=True), dict(closed_features=1, extra_spins=1))
        rows[2]["fs"]["s"] = 6
        with self.assertRaises(RuleGap):
            jurassic_free_progress(rows, packed=True)
