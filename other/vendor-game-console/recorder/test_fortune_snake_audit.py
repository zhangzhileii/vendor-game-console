"""金蛇招财核算回归。线图和原包的完整交叉核对另存现场记录。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from fortune_snake_audit import audit, generate_round, transition_report, ordinary_columns, draw_ordinary
from ways_engine import RuleGap


class SnakeAudit(unittest.TestCase):
    lines = [[0,4,8],[0,5,8],[0,5,9],[1,5,8],[1,5,9],
             [1,6,9],[1,6,10],[2,6,9],[2,6,10],[2,7,10]]
    table = {0: {"3": 500}, 7: {"3": 3}}

    def row(self, st, nxt):
        board = [7,7,7,99,0,0,0,0,7,7,7,99]
        paid = nxt == 1
        amount = 60 if paid else 0
        wp = {str(i): line for i, line in enumerate(self.lines, 1)}
        return dict(st=st, nst=nxt, rl=board, orl=board, cs=.02, ml=10,
                    fstc={"4":1} if st==4 else None, cwc=int(paid), pcwc=0,
                    tbb=2 if st == 1 else 0, np=amount-(2 if st == 1 else 0),
                    ge=[3 if paid else 2,11], irfs=False, itr=False, it=st==1,
                    tb=2 if st == 1 else 0, rcs=7, itff=not paid, wp=wp,
                    lw=dict.fromkeys(wp, .6), rwsp=dict.fromkeys(wp, 3),
                    gm=10 if paid else 0, ifsw=paid, tw=amount, aw=amount,
                    ctw=amount, ssaw=amount, _wallet_ok=None)

    def test_deferred_payment(self):
        first, last = self.row(1,4), self.row(4,1)
        rows = audit([first,last], 1, self.lines, self.table)
        self.assertEqual([(r["calculated_win"],r["differences"]) for r in rows], [(0,[]),(60,[])])
        bad = audit([dict(first,tw=60),dict(last,gm=0)],1,self.lines,self.table)
        self.assertIn("tw",bad[0]["differences"])
        self.assertIn("gm",bad[1]["differences"])
        board = [-1]+last["rl"][1:]
        for seq in ([first], [last], [first,dict(last,rl=board,orl=board)]):
            with self.assertRaises(RuleGap):
                audit(seq,1,self.lines,self.table)

    def test_independent_draws_and_closure(self):
        def build(draws):
            return generate_round(self.lines,self.table,.02,10,draws,symbol=7)
        rows = build([[0,4,8],[5,6,7],[]])
        self.assertEqual([s["tw"] for s in rows], [0,0,12])
        self.assertEqual([s["tb"] for s in rows], [2,0,0])
        check = audit([dict(s,_wallet_ok=None) for s in rows],1,self.lines,self.table)
        self.assertFalse(any(r["differences"] for r in check))
        self.assertEqual(transition_report(check)["conflicts"],0)
        normal = generate_round(self.lines,self.table,.02,10,[[7]*10])
        self.assertEqual(normal[0]["tw"],6)
        for draws in ([[0],[0],[]], [[3],[]], [[0,0],[]], [[0]], [[0],[],[1]], [[True],[]]):
            with self.assertRaises(RuleGap):
                build(draws)

    def test_column_draw_and_wrong_net(self):
        import random
        samples = [generate_round(self.lines,self.table,.02,10,[[s]*10])[0] for s in (0,7)]
        pools = ordinary_columns(samples+[self.row(1,4)],self.table)
        self.assertEqual([len(p) for p in pools],[2,2,2])
        rng = random.Random(71)
        draws = [draw_ordinary(pools,rng,self.lines,self.table,.02,10) for _ in range(24)]
        self.assertTrue(any(d["rl"] not in [s["rl"] for s in samples] for d in draws))
        bad = dict(draws[0],np=-999,ge=[2,11],itr=0,_wallet_ok=None)
        self.assertEqual(set(audit([bad],0,self.lines,self.table)[0]["differences"]),{"np","ge","itr"})
        with self.assertRaises(RuleGap):
            ordinary_columns([self.row(1,4)],self.table)

    def test_explicit_conflict_and_count(self):
        first,last = self.row(1,4),self.row(4,1)
        first["rl"] = first["orl"] = [-1]+first["rl"][1:]
        last["fstc"] = {"4":2}
        rows = audit([first,last],1,self.lines,self.table)
        self.assertIn("fstc",rows[1]["differences"])
        self.assertEqual(transition_report(rows)["examples"],
                         [dict(step=2,sample="holdout",added=[0],predicted=4,observed=1)])
