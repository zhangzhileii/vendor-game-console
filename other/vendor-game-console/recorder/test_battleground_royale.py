"""绝地大逃杀原窗 1835 的两步连消和纯百搭组合回归。"""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from battleground_royale import payout
from original_payout_audit import verify
from ways_engine import RuleGap

TABLE = [{'3': 10, '4': 20, '5': 30},
 {'3': 8, '4': 10, '5': 15},
 {'3': 8, '4': 10, '5': 15},
 {'3': 6, '4': 8, '5': 10},
 {'3': 5, '4': 6, '5': 8},
 {'3': 5, '4': 6, '5': 8},
 {'3': 3, '4': 5, '5': 6},
 {'3': 3, '4': 5, '5': 6},
 {'3': 2, '4': 4, '5': 5},
 {'3': 2, '4': 4, '5': 5},
 {'3': 1, '4': 2, '5': 3},
 {'3': 1, '4': 2, '5': 3}]
PAIR = [{'_wallet_ok': None,
  'aw': 1.2,
  'cs': 0.01,
  'ctw': 1.2,
  'fs': None,
  'gm': 1,
  'lw': {'5': 1.2},
  'ml': 10,
  'nst': 4,
  'orl': [2, 10, 5, 3, 12, 5, 11, 5, 12, 7, 11, 8, 8, 11, 10, 5, 2, 6, 12],
  'psid': 'sample',
  'ptbr': [2, 5, 7, 15],
  'rl': [2, 10, 5, 3, 12, 5, 11, 5, 12, 0, 11, 8, 8, 11, 10, 5, 2, 6, 12],
  'rns': None,
  'rwsp': {'5': 6},
  'sc': 0,
  'smc': 4,
  'smcp': [9],
  'snww': {'5': 2},
  'st': 1,
  'tb': 2.0,
  'tbb': 2.0,
  'tw': 1.2,
  'wp': {'5': [2, 5, 7, 9, 15]},
  'wpl': [2, 5, 7, 9, 15]},
 {'_wallet_ok': None,
  'aw': 1.2,
  'cs': 0.01,
  'ctw': 0.0,
  'fs': None,
  'gm': 2,
  'lw': None,
  'ml': 10,
  'nst': 1,
  'orl': [8, 2, 10, 11, 3, 12, 11, 8, 12, 0, 11, 8, 8, 8, 11, 10, 2, 6, 12],
  'psid': 'sample',
  'ptbr': [],
  'rl': [8, 2, 10, 11, 3, 12, 11, 8, 12, 0, 11, 8, 8, 8, 11, 10, 2, 6, 12],
  'rns': [[8], [11], [8], [8], []],
  'rwsp': None,
  'sc': 0,
  'smc': 4,
  'smcp': [9],
  'snww': None,
  'st': 4,
  'tb': 0,
  'tbb': 0,
  'tw': 0.0,
  'wp': None,
  'wpl': None}]


def check(rows):
    return verify("battleground-royale", rows, [TABLE], 1, None, {}, [])


class BattlegroundTests(unittest.TestCase):
    def test_cascade(self):
        self.assertEqual([x["differences"] for x in check(PAIR)], [[], []])
        changed = deepcopy(PAIR)
        changed[1]["gm"] += 1
        self.assertIn("gm", check(changed)[1]["differences"])
        with self.assertRaises(RuleGap):
            check(PAIR[:1])

    def test_pure_wild(self):
        table = dict(zip(map(str, [0, *range(2, 13)]), TABLE))
        result = payout([0, 4, 12, 8, 3, 0, 10, 12, 7, 0, 9, 6, 7, 7, 10, 7, 11, 9, 8], table, .01, 10)
        self.assertEqual(result["snww"]["0"], 1)
        self.assertEqual(result["snww"]["12"], 3)
        self.assertNotIn("2", result["wp"])
        self.assertEqual(result["lw"]["7"], 3)


if __name__ == "__main__":
    unittest.main()
