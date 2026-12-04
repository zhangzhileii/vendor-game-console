"""鲨鱼猎手第 406、407 行收齐第四枚猎人，以及最后一转的连消。"""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from pg_json_fields import read_extension
from shark_free import check_transition


class SharkFree(unittest.TestCase):
    def setUp(self):
        self.before, self.after, self.final = deepcopy(SAMPLES)

    def test_collect_four(self):
        check_transition(self.before, self.after)
        for key, wrong in (("as", 0), ("s", 6), ("ts", 10), ("ccc", 2), ("tcc", 1),
                           ("aw", 20.6), ("cmbv", 2), ("pmbv", 4), ("fscg", [{}]), ("tcc", False)):
            with self.subTest(field=key), self.assertRaises(ValueError):
                check_transition(self.before, dict(self.after, fs=dict(self.after["fs"], **{key:wrong})))
        with self.assertRaises(ValueError):
            check_transition(self.before, dict(self.after, psid="other"))
        with self.assertRaises(ValueError):
            check_transition(self.before, dict(self.after, rl=[0]*30))

    def test_last_cascade(self):
        key = ("shark-bounty", "v2")
        self.assertEqual(read_extension(key, "fs", self.final["fs"], self.final)[0], "fs")
        with self.assertRaises(ValueError):
            read_extension(key, "fs", dict(self.final["fs"], s=1), self.final)
        for symbol, value in ((16, 5), (16, 8), (17, 20)):
            mark = {"18": {"s": symbol, "mv": value}}
            self.assertEqual(read_extension(key, "fmf", mark, self.final), ("fmf", mark))
        with self.assertRaises(ValueError):
            read_extension(key, "fmf", {"18":{"s":16, "mv":20}}, self.final)


SAMPLES = [{'ctbb': 2.0,
  'fs': {'as': 0, 'aw': 20.6, 'ccc': 0, 'cmbv': 2.0, 'fscg': [], 'pmbv': 4.0, 's': 2, 'tcc': 3, 'ts': 10},
  'nst': 22,
  'psid': 'sample',
  'rl': [4, 4, 3, 3, 4, 7, 7, 7, 5, 5, 8, 7, 50, 7, 5, 6, 3, 3, 2, 2, 8, 7, 7, 7, 5, 9, 11, 11, 11, 6],
  'st': 21,
  'tb': 0,
  'tw': 0.5},
 {'ctbb': 2.0,
  'fs': {'as': 5,
         'aw': 22.6,
         'ccc': 1,
         'cmbv': 4.0,
         'fscg': [{'cmbv': 0.8, 'pmbv': 1.2}],
         'pmbv': 6.0,
         's': 7,
         'tcc': 0,
         'ts': 15},
  'nst': 21,
  'psid': 'sample',
  'rl': [4, 4, 3, 3, 4, 7, 5, 5, 5, 5, 10, 10, 8, 50, 5, 6, 3, 3, 2, 2, 6, 6, 8, 15, 5, 9, 11, 11, 11, 6],
  'st': 22,
  'tb': 0,
  'tw': 2.0},
 {'ctbb': 2.0,
  'fs': {'as': 0, 'aw': 28.8, 'ccc': 0, 'cmbv': 4.0, 'fscg': [], 'pmbv': 6.0, 's': 0, 'tcc': 0, 'ts': 15},
  'nst': 1,
  'psid': 'sample',
  'rl': [10,
         5,
         7,
         5,
         5,
         10,
         10,
         10,
         5,
         16,
         8,
         8,
         8,
         8,
         11,
         3,
         7,
         7,
         7,
         10,
         6,
         4,
         4,
         10,
         15,
         8,
         8,
         11,
         11,
         11],
  'st': 22,
  'tb': 0,
  'tw': 0.0}]
