"""宝石矿工只核对原包已观察到的末步倍率。"""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from pg_json_fields import read_extension


class GemFields(unittest.TestCase):
    def test_five_requires_matching_column(self):
        game = ("gemstones-gold", "v2")
        mf = {k: dict(zip("012345", values)) for k, values in
              (("t", [0,-1,-1,1,0,-1]), ("l", [1,-1,-1,0,1,-1]), ("v", [3,0,0,5,3,0]))}
        si = dict(rl=[2]*30, mf=mf, st=4, nst=1, gm=5)
        self.assertEqual(read_extension(game, "cgm", 5, si), ("cgm", 5))
        with self.assertRaises(ValueError):
            read_extension(game, "cgm", 6, dict(si, gm=6))

    def test_free_pending_and_finished(self):
        game = ("gemstones-gold", "v2")
        fs = {"as":0, "s":3, "ts":10, "aw":2.5, "caw":1.8}
        si = dict(rl=[2]*30, st=22, nst=22, tb=0, tbb=0, aw=3.5, tw=0)
        self.assertEqual(read_extension(game, "fs", fs, si), ("fs", fs))
        for change in (dict(tw=1.8), dict(tb=1), dict(nst=1)):
            with self.assertRaises(ValueError):
                read_extension(game, "fs", fs, dict(si, **change))
        for change in ({"s":True}, {"as":1}, {"caw":-1}, {"ts":9}):
            with self.assertRaises(ValueError):
                read_extension(game, "fs", {**fs, **change}, si)
        end = dict(fs, s=0, caw=0)
        self.assertEqual(read_extension(game, "fs", end, dict(si, nst=1)), ("fs", end))

    def test_final(self):
        game = ("gemstones-gold", "v2")
        mf = {k: dict(zip("012345", values)) for k, values in
              (("t", [-1,0,0,0,-1,-1]), ("l", [-1,0,1,0,-1,-1]), ("v", [0,2,2,2,0,0]))}
        si = dict(rl=[2]*30, mf=mf, st=4, nst=1, gm=4)
        self.assertEqual(read_extension(game, "mf", mf, si), ("mf", mf))
        self.assertEqual(read_extension(game, "cgm", 4, si), ("cgm", 4))
        for changes in (dict(nst=4), dict(gm=3), dict(mf=None), dict(rl=[]),
                        dict(mf=dict(mf, l={**mf["l"], "2":0})),
                        dict(mf=dict(mf, l={**mf["l"], "2":False}))):
            with self.assertRaises(ValueError):
                read_extension(game, "cgm", 4, dict(si, **changes))
