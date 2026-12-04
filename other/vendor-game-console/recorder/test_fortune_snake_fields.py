"""金蛇招财两份独立录制的重转和结算字段。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from pg_json_fields import read_extension


def check(row):
    for key in ("itff", "rcs"):
        if read_extension(("fortune-snake", "v2"), key, row[key], row) != (key, row[key]):
            raise AssertionError(key)


class SnakeFields(unittest.TestCase):
    def test_respin_and_settlement(self):
        check(dict(st=1, nst=4, itff=True, rcs=6, rl=[6,6,6,99,-1,-1,-1,0,-1,-1,-1,99]))
        check(dict(st=4, nst=4, itff=True, rcs=7, rl=[7,7,7,99,0,0,0,0,7,7,7,99]))
        end = dict(st=4, nst=1, itff=False, rcs=7, rl=[7,7,7,99,0,0,0,0,7,7,7,99])
        check(end)
        check(dict(st=4, nst=1, itff=False, rcs=5, rl=[5,5,5,99,0,-1,0,0,5,5,5,99]))
        for change in (dict(rcs=6), dict(rcs=True), dict(itff=True), dict(nst=21),
                       dict(rl=[0]+end["rl"][1:]), dict(rl=end["rl"][:-1])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check(dict(end, **change))
