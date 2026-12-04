"""百鬼夜行 v2 揭晓格与连消结束标记。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from pg_json_fields import read_extension

GAME = ("spirited-wonders", "v2")


class SpiritFields(unittest.TestCase):
    def setUp(self):
        self.si = dict(st=4, nst=1, orl=[-3, -3] + [5]*26, rl=[11, 11] + [5]*26)

    def test_reveal(self):
        self.assertEqual(read_extension(GAME, "msp", {"11": [1, 0]}, self.si), ("msp", {"11": [1, 0]}))
        for value in ({"3": [0, 1]}, {"11": [0]}, {"11": [0, 0]}, {"11": [False, 1]},
                      {"11": [0, 28]}, {"11": []}, {"11": [0], "3": [1]}):
            with self.assertRaises(ValueError):
                read_extension(GAME, "msp", value, self.si)

    def test_new_symbol_and_unchanged_cells(self):
        self.si["rl"][:2] = [9, 9]
        self.assertEqual(read_extension(GAME, "msp", {"9": [0, 1]}, self.si)[0], "msp")
        self.si["rl"][2] = 8
        with self.assertRaises(ValueError):
            read_extension(GAME, "msp", {"9": [0, 1]}, self.si)

    def test_end(self):
        self.assertEqual(read_extension(GAME, "spc", 3, self.si), ("spc", 3))
        self.assertEqual(read_extension(GAME, "spc", 3, dict(self.si, nst=4)), ("spc", 3))
        with self.assertRaises(ValueError):
            read_extension(GAME, "spc", 3, dict(self.si, st=1))
        for value, end in ((3, 21), (4, 1), (True, 1), (3.0, 1)):
            with self.assertRaises(ValueError):
                read_extension(GAME, "spc", value, dict(self.si, nst=end))
