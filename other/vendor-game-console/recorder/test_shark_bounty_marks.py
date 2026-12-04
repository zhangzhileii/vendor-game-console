"""鲨鱼猎手 v2 新增、继承和移动后的标记使用各自盘面位置。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from pg_json_fields import read_extension


class SharkMarks(unittest.TestCase):
    def test_ten_moves_after_drop(self):
        game = ("shark-bounty", "v2")
        for key, pos in (("nfmf","16"), ("pfmf","16"), ("fmf","17")):
            marks = {pos: {"s":16,"mv":10}}
            self.assertEqual(read_extension(game,key,marks,{"rl":[0]*30,key:marks}), (key,marks))
            for symbol, value in ((15,10),(17,10),(16,11),(16,10.0)):
                bad = {pos: {"s":symbol,"mv":value}}
                with self.assertRaises(ValueError):
                    read_extension(game,key,bad,{"rl":[0]*30,key:bad})

    def test_mark_shapes(self):
        game = ("shark-bounty", "v2")
        for key in ("pfmf", "nfmf", "fmf"):
            for value in [None, {}, {"16": {"s": 15, "mv": 1}, "8": {"s": 15, "mv": 3}}]:
                self.assertEqual(read_extension(game, key, value, {"rl": [0]*30, key: value}), (key, value))
            for value in [{"30": {"s": 15, "mv": 1}}, {"8": {"s": 14, "mv": 1}},
                          {"8": {"s": 15, "mv": True}}, {"8": {"s": 15, "mv": 4}},
                          {"8": {"s": 15, "mv": 1, "extra": 0}}]:
                with self.assertRaises(ValueError):
                    read_extension(game, key, value, {"rl": [0]*30, key: value})

    def test_fifteen_on_medium_shark(self):
        for key in ("nfmf", "fmf", "pfmf"):
            mark = {"3": {"s": 16, "mv": 15}}
            game = ("shark-bounty", "v2")
            self.assertEqual(read_extension(game, key, mark, {"rl": [0]*30, key: mark}), (key, mark))
            for symbol, value in ((15, 15), (16, 14), (17, 15)):
                bad = {"3": {"s": symbol, "mv": value}}
                with self.assertRaises(ValueError):
                    read_extension(game, key, bad, {"rl": [0]*30, key: bad})

    def test_large_shark_moves_with_thirty(self):
        game = ("shark-bounty", "v2")
        for key, pos in (("nfmf", "6"), ("pfmf", "6"), ("fmf", "9")):
            mark = {pos: {"s": 17, "mv": 30}}
            step = {"rl": [0]*30, key: mark}
            self.assertEqual(read_extension(game, key, mark, step), (key, mark))
            for symbol, amount in ((16, 30), (15, 30), (17, 29), (17, 30.0)):
                with self.assertRaises(ValueError):
                    read_extension(game, key, {pos: {"s": symbol, "mv": amount}}, step)

    def test_merged_mark(self):
        game = ("shark-bounty", "v2")
        initial = dict(rl=[0]*30, st=1, nst=1, mfmf=None)
        self.assertEqual(read_extension(game, "mfmf", None, initial), ("mfmf", None))
        mark = {"27": {"s": 18, "mv": 9}}
        prior = {str(i): {"s":15,"mv":n} for i,n in enumerate([2,1,1,1,1,1,1,1])}
        step = dict(rl=[0]*30, st=4, nst=4, mfmf=mark, nfmf=mark, pfmf=prior)
        for key in ("mfmf", "nfmf"):
            self.assertEqual(read_extension(game, key, mark, step), (key, mark))
        for changed in (dict(st=1), dict(mfmf=None), dict(rl=[]), dict(pfmf={}), dict(pfmf=dict(prior, **{"8":{"s":15,"mv":1}}))):
            with self.assertRaises(ValueError):
                read_extension(game, "nfmf", mark, dict(step, **changed))
        with self.assertRaises(ValueError):
            read_extension(game, "mfmf", {"29": {"s": 18, "mv": 9.0}}, step)

    def test_merge_after_drop_and_carry(self):
        from shark_free import check_merged
        before = {str(i): {"s":15,"mv":1} for i in (1, 2, 8, 12, 18)}
        moved = {str(i): {"s":15,"mv":1} for i in (3, 4, 8, 12, 18)}
        previous = dict(psid="p", fmf=before, ptbr=[3,4])
        merged = {"18":{"s":18,"mv":5}}
        step = dict(psid="p", st=4, nst=4, pfmf=moved, mfmf=merged, nfmf=merged)
        check_merged(previous, step)
        with self.assertRaises(ValueError):
            check_merged(previous, dict(step, pfmf=before))
        check_merged(step, dict(step, nfmf=None, mfmf={"19":{"s":18,"mv":5}}))
        with self.assertRaises(ValueError):
            check_merged(step, dict(step, nfmf=None, mfmf={"19":{"s":18,"mv":6}}))
