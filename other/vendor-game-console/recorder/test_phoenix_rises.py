"""凤凰传奇原票 1497 第 426 次导航的触发和两步免费原包。"""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from original_payout_audit import GAMES, verify
from compile_engine import captured_steps
from phoenix_rises import RULES, TABLE, missing_features
from ways_engine import RuleGap


class PhoenixPayoutTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {"entry": {"path": "/82/index.html"}}
        self.sources = [{"path": TABLE[0], "sha256": TABLE[1], "paytable": True},
                        {"path": RULES[0], "sha256": RULES[1], "rules": True}]
        self.tables = [[dict(zip(("3", "4", "5"), rates)) for rates in (
            (30, 60, 150), (20, 50, 120), (15, 45, 100), (10, 45, 80),
            (6, 15, 50), (6, 15, 50), (5, 10, 40), (5, 10, 40))]]
        template = dict(st=1, nst=2, cs=.01, ml=10, tb=2, tw=0, ctw=0, wp=None, rwsp=None,
                        lw=None, _same_parent=False, _wallet_ok=True)
        free = dict(gmli=2, ts=12)
        self.steps = [
            dict(template, sc=6, rl=[5,7,5,9,9,1,3,1,9,1,8,3,1,1,1],
                 fs={**free, "as":0, "s":12, "gml":2, "ngml":2, "aw":0}),
            dict(template, st=2, tb=0, sc=2, _same_parent=True, rl=[8,7,5,8,9,3,3,4,7,1,6,5,3,1,5],
                 fs={**free, "as":0, "s":11, "gml":2, "ngml":4, "aw":0}),
            dict(template, st=2, tb=0, sc=1, _same_parent=True, rl=[7,5,8,7,8,3,3,5,7,1,5,3,4,5,3],
                 fs={**free, "as":0, "s":10, "gml":4, "ngml":6, "aw":2.4}, wp={"7":[0,3,8]},
                 rwsp={"7":6}, lw={"7":.6}, snww={"7":1}, ctw=2.4, tw=2.4),
        ]

    def check(self, steps):
        return verify("phoenix-rises", steps, self.tables, 1, None, self.manifest, self.sources)

    def test_recalculate_and_flag_capture_cut_mid_free_round(self):
        rows = self.check(self.steps)
        self.assertEqual([row["differences"] for row in rows], [[], [], []])
        self.assertEqual((rows[-1]["calculated_win"], rows[-1]["set"]), (2.4, "holdout"))
        self.assertIn("末步", " ".join(missing_features(self.steps)))

    def test_affected_round_needs_parent_match_steps_and_prize(self):
        for field, value in (("_same_parent", False), ("fs", dict(self.steps[-1]["fs"], aw=20))):
            with self.subTest(field=field), self.assertRaises(RuleGap):
                self.check([*self.steps[:2], dict(self.steps[2], **{field: value})])
        altered = deepcopy(self.steps)
        del altered[-1]["snww"]
        self.assertEqual(self.check(altered)[-1]["differences"], ["snww"])
        self.assertEqual(self.check([dict(self.steps[0], _wallet_ok=False)])[0]["differences"], ["原包内余额"])

    def test_original_route_version_entry_and_digests(self):
        self.assertIn(("phoenix-rises", "v2"), GAMES)
        self.assertNotIn(("phoenix-rises", "v4"), GAMES)
        self.manifest["entry"]["path"] = "/99/index.html"
        with self.assertRaises(RuleGap):
            self.check(self.steps)
        self.manifest["entry"]["path"] = "/82/index.html"
        self.sources[0]["sha256"] = RULES[1]
        with self.assertRaises(RuleGap):
            self.check(self.steps)

    def test_source_parent_cannot_be_missing_or_swapped(self):
        route = "/game-api/phoenix-rises/v2/Spin"
        origin = "https://example.invalid"
        bundle = {"spin_paths": [route], "origin_routes": {origin: ["POST " + route]}}
        rows = []
        for i, step in enumerate(self.steps):
            raw = {k: v for k, v in step.items() if not k.startswith("_")}
            raw.update(sid=str(i + 1), psid="1", blb=20, blab=20 - step["tb"], bl=20 - step["tb"] + step["tw"])
            rows.append({"url": origin + route, "method": "POST", "status": 200, "_pg_dt": {"si":raw}})
        self.assertTrue(all(not row["differences"] for row in self.check(captured_steps(rows, bundle))))
        rows[2]["_pg_dt"]["si"]["psid"] = "different"
        with self.assertRaisesRegex(RuleGap, "同一付费局"):
            self.check(captured_steps(rows, bundle))
        del rows[2]["_pg_dt"]["si"]["psid"]
        with self.assertRaisesRegex(RuleGap, "父局号"):
            captured_steps(rows, bundle)


if __name__ == "__main__":
    unittest.main()
