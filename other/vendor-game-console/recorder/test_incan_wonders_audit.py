"""印加奇迹原表编号、重转锁列及入场空字段回归。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from incan_wonders_audit import audit, line_order
from pg_json_fields import read_extension
from ways_engine import RuleGap


class IncanAudit(unittest.TestCase):
    lines = [[1,4,7], [0,3,6], [2,5,8], [0,4,8], [2,4,6]]
    table = {i: {"3": n} for i,n in enumerate((50,20,10,5,3,2),2)}

    def test_original_numbering(self):
        rows = [dict(icon=dict(img_src=["iw_paytable_paylines pl"+str(v)]), value=str(i))
                for i,v in enumerate([2,1,3,4,5],1)]
        doc = dict(data=[dict(segment_id="payline",segment_content=[dict(id="payline_table",content=rows)])])
        self.assertEqual(line_order(doc), [2,1,3,4,5])
        rows[0]["icon"] = rows[1]["icon"]
        with self.assertRaises(RuleGap):
            line_order(doc)

    def test_reel_and_payout(self):
        start = [6]*6+[7]*3
        end = [6]*8+[5]
        first = dict(st=1,nst=4,tb=2.5,ml=10,cs=.05,rl=start,orl=start,rcl=2,gm=1,
                     ssaw=0,ctw=0,tw=0,aw=0,_wallet_ok=None)
        last = dict(first,st=4,nst=1,tb=0,rl=end,orl=end,fstc={"4":1},ctw=4.5,tw=4.5,aw=4.5,
                    wp={k:self.lines[int(k)-1] for k in "125"},
                    lw=dict.fromkeys("125",1.5),rwsp=dict.fromkeys("125",3))
        got = audit([first,last],1,self.lines,self.table)
        self.assertFalse(any(x["differences"] for x in got))
        swapped = [self.lines[1],self.lines[0],*self.lines[2:]]
        self.assertIn("wp",audit([first,last],1,swapped,self.table)[1]["differences"])
        broken = [4]+end[1:]
        for seq in ([first], [last], [first,dict(last,rl=broken,orl=broken)],
                    [dict(first,rl=[6]*9,orl=[6]*9)]):
            with self.assertRaises(RuleGap):
                audit(seq,1,self.lines,self.table)

    def test_strip(self):
        game = ("incan-wonders","v2")
        opening = dict(rl=[3]*3+[2]*3+[4]*3,ism=False,smr=None)
        self.assertEqual(read_extension(game,"smr",None,opening),("smr",None))
        row = dict(rl=[6]*8+[5],st=4,nst=1,rcl=2,ism=True,isf=False,smr=[6,6,6,5,5])
        self.assertEqual(read_extension(game,"smr",row["smr"],row),("smr",row["smr"]))
        for bad in ([6]*5,[6,6,5],None):
            with self.assertRaises(ValueError):
                read_extension(game,"smr",bad,dict(row,smr=bad))

    def test_multiplier_chain(self):
        game = ("incan-wonders","v2")
        start = [6]*3+[3]*3+[6]*3
        first = dict(st=1,nst=4,tb=2.5,ml=10,cs=.05,rl=start,orl=start,rcl=1,gm=1,
                     ssaw=0,ctw=0,tw=0,aw=0,_wallet_ok=None)
        full = dict(first,st=4,nst=3,tb=0,rl=[6]*9,orl=[6]*9,fstc={"4":1},ctw=7.5,
                    ism=True,ibs=True,isf=False,smr=[3,6,6,6,5],
                    wp={str(i+1):line for i,line in enumerate(self.lines)},
                    lw=dict.fromkeys("12345",1.5),rwsp=dict.fromkeys("12345",3))
        cells = [0]*9
        seq = [first,full]
        for n,pos in enumerate([3,7,8,1,-1],1):
            if pos >= 0:
                cells[pos] = 2
            paid = 60 if pos < 0 else 0
            board = [6 if pos < 0 else -1]*9
            seq.append(dict(first,st=3,nst=1 if paid else 3,tb=0,rl=board,orl=board,rcl=-1,
                            gm=sum(cells),ism=False,ibs=True,isf=False,ctw=paid,tw=paid,aw=paid,
                            fstc={"4":1,"3":n},bns=dict(mrl=cells.copy(),nmp=pos,lws=6,ltw=1.2)))
        for step in seq[1:]:
            for key in ("ism","ibs","bns"):
                if key in step:
                    self.assertEqual(read_extension(game,key,step[key],step),(key,step[key]))
        def run(rows):
            return audit(rows,1,self.lines,self.table)
        self.assertFalse(any(x["differences"] for x in run(seq)))
        self.assertIn("tw",run(seq[:-1]+[dict(seq[-1],tw=7.5)])[-1]["differences"])
        for rows in (seq[:-1], seq[:2]+seq[3:], seq[:3]+seq[2:],
                     seq[:-1]+[dict(seq[-1],gm=9)], seq[:-1]+[dict(seq[-1],tb=2.5)]):
            with self.assertRaises(RuleGap):
                run(rows)
        for b in (dict(seq[-1]["bns"],nmp=0),dict(seq[-1]["bns"],mrl=[1]*9),
                  dict(seq[-1]["bns"],unknown=True)):
            with self.assertRaises(ValueError):
                read_extension(game,"bns",b,dict(seq[-1],bns=b))

    def test_left_reel_uniform_strip_checks_actual_lines(self):
        game = ("incan-wonders","v2")
        board = [4,4,6,4,4,4,4,4,4]
        row = dict(rl=board,orl=board,st=4,nst=1,rcl=0,ism=True,isf=False,ibs=False,smr=[4]*5,
                   wp={"1":[1,4,7],"2":[0,3,6],"4":[0,4,8]})
        for key in ("ism","rcl","smr","isf"):
            self.assertEqual(read_extension(game,key,row[key],row),(key,row[key]))
        for change in (dict(wp=dict(row["wp"], **{"3":[2,5,8]})),dict(orl=[4]*9),
                       dict(smr=[6]*5),dict(nst=4),dict(rcl=1)):
            bad = dict(row,**change)
            with self.assertRaises(ValueError):
                read_extension(game,"ism",True,bad)

    def test_middle_lower_reel_checks_actual_lines(self):
        game = ("incan-wonders","v2")
        board = [6,6,6,6,6,3,6,6,6]
        row = dict(rl=board,orl=board,st=4,nst=1,rcl=1,ism=True,isf=False,ibs=False,smr=[6]*5,
                   wp={k:self.lines[int(k)-1] for k in "1245"})
        self.assertEqual(read_extension(game,"ism",True,row),("ism",True))
        two = [6,6,6,3,6,3,6,6,6]
        for change in (dict(rl=two,orl=two,wp={k:row["wp"][k] for k in "145"}),
                       dict(wp={k:self.lines[int(k)-1] for k in "1345"}),
                       dict(smr=[6,6,6,6,5])):
            with self.assertRaises(ValueError):
                read_extension(game,"ism",True,dict(row,**change))

    def test_uniform_strip_is_not_the_paid_board(self):
        game = ("incan-wonders","v2")
        board = [6,6,6,5,6,6,6,6,6]
        row = dict(rl=board,orl=board,st=4,nst=1,rcl=1,ism=True,isf=False,ibs=False,smr=[6]*5,
                   wp={k:self.lines[int(k)-1] for k in "1345"})
        self.assertEqual(read_extension(game,"smr",row["smr"],row),("smr",[6]*5))
        for changes in (dict(wp={}),dict(orl=[6]*9),dict(smr=[5]*5),dict(ibs=True)):
            bad = dict(row,**changes)
            with self.assertRaises(ValueError):
                read_extension(game,"smr",bad["smr"],bad)
