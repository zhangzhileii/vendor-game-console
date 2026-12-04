"""韩宫御宴免费局计数与掉落组合格的原包回归。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "converter/lib"))
from pg_json_fields import read_extension
from pg_cascade_fields import banquet_blocks
from banquet_audit import audit, layout, cascade
from ways_engine import RuleGap


class BanquetFields(unittest.TestCase):
    def test_cascade_before_free_keeps_two_totals(self):
        game = ("the-queens-banquet","v2")
        fs = {"as":0,"s":10,"ts":10,"aw":0,"m":1}
        row = dict(rl=[6]*30,st=4,nst=21,sc=4,tb=0,tw=0,aw=1.1,ssaw=1.1,fstc={"4":1},fs=fs)
        self.assertEqual(read_extension(game,"fs",fs,row),("fs",fs))
        extra=dict(fs,s=14,ts=14)
        six=dict(row,sc=6,aw=1.5,ssaw=1.5,fstc={'4':3},fs=extra)
        self.assertEqual(read_extension(game,'fs',extra,six),('fs',extra))
        for bad in (dict(extra,s=10,ts=10),dict(extra,s=13),dict(extra,ts=15),dict(extra,**{'as':2})):
            with self.assertRaises(ValueError):
                read_extension(game,'fs',bad,dict(six,fs=bad))
        for delta in (dict(fstc=None),dict(ssaw=0),dict(sc=3)):
            with self.assertRaises(ValueError):
                read_extension(game,"fs",fs,dict(row,**delta))

    def test_synchronised_reels_and_wrong_award(self):
        board = [2]*5+[3]*5+[4]*5+[5]*5+[6]*5+[7]*5
        row = dict(orl=board,rl=board[:10]+[3]*5+board[15:],csr=[1,2],trl=[8]*4,
                   st=1,nst=1,cs=0.01,ml=10,tb=2,tbb=2,np=-2,lwa=0,gwt=-1,sc=0,nowpr=[5,6,6,6,6,5],now=32400,
                   wp=None,bwp=None,twp=None,snww=None,rwsp=None,lw=None,tw=0,ctw=0,
                   aw=0,ssaw=0,fs=None,fstc=None,_wallet_ok=None,ebbor={},esbor={},ebb={},esb={},eb={},es={},rs=None,ge=[1,11],pcwc=0,cwc=0)
        tables = [[dict.fromkeys("3456",1) for _ in range(11)]]
        self.assertFalse(audit([row],0,tables)[0]["differences"])
        for field,value in (("gwt",1),("tbb",0),("np",2),("lwa",False),("tw",1),("rl",board),("snww",{"2":1}),("nst",4),
                            ("pr",[0]),("tptbr",[1]),("cwc",1),("ge",[2,11]),("pcwc",1),("eb",{"1":{}})):
            self.assertIn(field,audit([dict(row,**{field:value})],0,tables)[0]["differences"])
        with self.assertRaises(RuleGap):
            layout(dict(row,csr=[1,3]))

    def test_cascade_rebuild(self):
        # 第 2 列上方银框转金，下面一格消除。底轴去掉首格，从右侧补入。
        frame = dict(bt=1,ls=2,fp=5,lp=6)
        prev = ([7]*30,{"1":frame},{5,6,9},[3,4,5,6],{0})
        rs = dict(esst={"1":dict(os=7,ns=4)},rns=[[],[8],[],[],[],[]],trns=[10])
        rs["espt"] = {"1":dict(op=[5,6],np=[6,7])}
        nxt = dict(csr=[2,3],rs=rs,ebb={"3":dict(bt=1,ls=1,fp=6,lp=7)})
        board, bottom, removed = cascade(prev,nxt)
        self.assertEqual((board[5:10],bottom,removed),([8,4,4,7,7],[4,5,6,10],{9}))
        for change in (dict(ebb={}),dict(rs=dict(rs,trns=[])),dict(rs=dict(rs,espt={})),
                       dict(rs=dict(rs,rns=[[],[],[8],[],[],[]])),
                       dict(rs=dict(rs,esst={"1":dict(os=7,ns=0)}))):
            with self.assertRaises(RuleGap):
                cascade(prev,dict(nxt,**change))
        gold = (prev[0],{"1":dict(frame,ls=1)},*prev[2:])
        wild = dict(csr=[2,3],rs=dict(rs,esst={"1":dict(os=7,ns=0)}),ebb={"3":dict(bt=2,ls=1,fp=6,lp=7)})
        self.assertEqual(cascade(gold,wild)[0][5:10],[8,0,0,7,7])

    def test_independent_draws_and_copies(self):
        from banquet_audit import advance, draw_reels
        same = [1,2,3,4]
        game = ("the-queens-banquet","v2")
        self.assertEqual(read_extension(game,"csr",same,dict(rl=[5]*30)),("csr",same))
        with self.assertRaises(ValueError):
            read_extension(game,"csr",[1,3,2,4],dict(rl=[5]*30))
        cols, frames = draw_reels(same,{0:[3]*5,1:[8,8,9,5,5],5:[4]*5},{(5,6):(1,2)})
        self.assertEqual(cols[1:5],[[8,8,9,5,5]]*4)
        self.assertEqual(len(frames),4)
        previous = (sum(cols,[]),{str(a):dict(fp=a,lp=b,bt=k,ls=l)
                    for (a,b),(k,l) in frames.items()},
                    {j for c in same for j in (c*5,c*5+1,c*5+3,c*5+4)},[7,8,9,10],{1})
        out = advance(previous,same,{0:[],1:[6,6],5:[]},[3],{(5,6):(2,1)},{5:4})
        self.assertEqual(out["board"][5:25],[6,6,4,4,9]*4)
        self.assertEqual(out["bottom"],[7,9,10,3])
        self.assertEqual(out["moves"]["20"],dict(op=[20,21],np=[22,23]))
        self.assertEqual(out["frames"][22,23],(1,1))
        self.assertEqual(out["frames"][20,21],(2,1))
        for fills,blocks in [({0:[],1:[6,5],5:[]},{(5,6):(2,1)}),
                             ({0:[],1:[1,1],5:[]},{(5,6):(1,2)}),
                             ({0:[],1:[6,6],2:[],5:[]},{}),({0:[0],1:[],5:[]},{})]:
            with self.assertRaises(RuleGap):
                draw_reels(same,fills,blocks)

    def test_full_round_and_free_multiplier(self):
        from banquet_audit import generate_round
        tables = [[dict.fromkeys("3456",10) for _ in range(11)]]
        def initial(first, copied, fourth):
            return dict(same=[1,2], fills={0:[first,3,4,5,6],1:[copied,8,8,8,8],
                                         3:[fourth,8,8,8,8],4:[8]*5,5:[8]*5},
                        frames={}, bottom=[9,10,11,12])
        blank, win, trigger = initial(7,12,8), initial(2,2,8), initial(1,1,1)
        def refill(request):
            self.assertEqual(request["sizes"],{0:1,1:1,3:0,4:0,5:0})
            self.assertEqual((request["bottom"],request["silver"]),(0,[]))
            return dict(fills={0:[7],1:[12],3:[],4:[],5:[]},bottom=[],frames={},silver={})
        def once(request):
            return win if request["initial"] else refill(request)
        paid = generate_round(tables,0.01,10,once)
        self.assertEqual([(r["st"],r["nst"],r["tb"],r["tw"]) for r in paid],
                         [(1,4,2,1),(4,1,0,0)])
        self.assertEqual([(r["tbb"],r["np"],r["lwa"]) for r in paid],[(2,-1,0),(0,0,0)])
        from banquet_audit import read_tiers
        # 总投注为2，首步赢1。改变本窗配置后恰好命中第一档。
        wt=dict(mw=0.5,bw=20,mgw=35,smgw=50)
        tiers=read_tiers(dict(wt=wt))
        self.assertEqual([r["gwt"] for r in generate_round(tables,0.01,10,once,tiers=tiers)],[1,-1])
        self.assertEqual([r["gwt"] for r in paid],[-1,-1])
        for bad in (None,{},dict(wt,mw=True),dict(wt,mw=20),dict(wt,bw=36),dict(wt,smgw=float("inf"))):
            with self.assertRaises(RuleGap):
                read_tiers(dict(wt=bad))
        self.assertEqual(paid[0]["pr"],[0,5,10])
        sequence = iter([trigger,win,win]+[blank]*8)
        free = generate_round(tables,0.01,10,lambda r:next(sequence) if r["initial"] else refill(r))
        self.assertEqual(len(free),13)
        self.assertEqual([(r["tbb"],r["np"],r["lwa"]) for r in free[:5]],
                         [(2,-2,0),(0,1,1),(0,0,0),(0,2,1),(0,0,0)])
        self.assertEqual([r["tw"] for r in free[:5]],[0,1,0,2,0])
        self.assertEqual([r["fs"]["m"] for r in free[:5]],[1,1,2,2,3])
        self.assertEqual(free[-1]["fs"],{"as":0,"s":0,"ts":10,"m":3,"aw":3})
        self.assertEqual((free[-1]["nst"],free[-1]["aw"],sum(r["tb"] for r in free)),(1,3,2))
        # 四个 Scatter 与普通中奖同盘时，先消除。停下来的下一步才发十次免费。
        together = dict(win,bottom=[1,1,1,1])
        sequence = iter([together]+[blank]*10)
        delayed = generate_round(tables,0.01,10,lambda r:next(sequence) if r["initial"] else refill(r))
        self.assertEqual([(r["sc"],r["nst"]) for r in delayed[:2]],[(4,4),(4,21)])
        self.assertIsNone(delayed[0]["fs"])
        self.assertEqual(delayed[1]["fs"]["s"],10)
        self.assertEqual(delayed[-1]["aw"],1)
        self.assertEqual(delayed[-1]["fs"]["aw"],0)
        with self.assertRaises(RuleGap):
            generate_round(tables,0.01,10,once,limit=1)
        with self.assertRaises(RuleGap):
            generate_round(tables,0.01,10,lambda r:trigger)
        with self.assertRaises(RuleGap):
            generate_round(tables,0.01,10,lambda r:dict(blank,bottom=[2]))

    def test_free(self):
        game = ("the-queens-banquet", "v2")
        fs = {"as":0,"s":9,"ts":10,"aw":13.8,"m":2}
        row = dict(rl=[6]*30,st=22,nst=22,tb=0,tw=12.8,aw=13.8,fstc={"21":1,"22":1},fs=fs)
        self.assertEqual(read_extension(game,"fs",fs,row),("fs",fs))
        for delta in (dict(m=3),dict(s=8),dict(aw=13),dict(ts=12),dict(m=True),dict(extra=0)):
            bad = dict(fs,**delta)
            with self.assertRaises(ValueError):
                read_extension(game,"fs",bad,dict(row,fs=bad))
        for delta in (dict(nst=1),dict(tb=2),dict(fstc={"21":True,"22":1})):
            with self.assertRaises(ValueError):
                read_extension(game,"fs",fs,dict(row,**delta))

    def test_renumbered_frames(self):
        from copy import deepcopy
        game = ("the-queens-banquet","v2")
        a,b = dict(bt=1,ls=1,fp=12,lp=13),dict(bt=1,ls=1,fp=17,lp=18)
        rs = dict(esst={k:dict(os=12,ns=7) for k in ("9","11","13")},rc=2,trns=[12],
                  esteb={"11":a,"13":b},rns=[[],[],[],[],[],[]],isr=True,
                  rnebk=[None,None,[10],[11],None,None],bweb={},espt={})
        row = dict(rl=[7]*30,orl=[7]*30,csr=[1,2,3],ebb={"10":a,"11":b},rs=rs)
        original = deepcopy(rs)
        self.assertEqual(read_extension(game,"rs",rs,row),("rs",original))
        for delta in (dict(ebb={"11":a,"10":b}),dict(ebb={"10":a,"11":b,"12":a}),
                      dict(orl=[4]*30),dict(csr=[2,3])):
            with self.assertRaises(ValueError):
                read_extension(game,"rs",rs,dict(row,**delta))

    def test_block_column(self):
        cols = [None,None,None,[6],None,None]
        block = dict(bt=1,ls=1,fp=17,lp=19)
        self.assertTrue(banquet_blocks({"6":block},cols))
        self.assertFalse(banquet_blocks({"5":block},cols))
        for delta in (dict(lp=20),dict(fp=18,lp=17),dict(bt=True),dict(extra=0)):
            self.assertFalse(banquet_blocks({"6":dict(block,**delta)},cols))

    def test_copied_frame_ids(self):
        from banquet_audit import _assign
        retained = {"2":dict(fp=8,lp=9,bt=2,ls=1),"8":dict(fp=13,lp=14,bt=2,ls=1)}
        blocks = {(8,9):(2,1),(13,14):(2,1),(5,6):(2,1),(10,11):(2,1)}
        self.assertEqual(_assign([1,2],blocks,retained,False)[1],[None,[9],[10,11],None,None,None])
        self.assertEqual(_assign([1,2],dict(list(blocks.items())[:2]),retained,False)[1],[None,None,[3],None,None,None])

    def test_optional_offline_shift_preserves_whole_frame(self):
        import random
        from banquet_audit import ColumnDraw
        bank=[(22,dict(fills={2:[5,5]},frames={(10,11):(1,2)},bottom=[],silver={}))]
        strict=ColumnDraw(bank,random.Random(9))
        with self.assertRaises(RuleGap):
            strict._column(22,2,4)
        sample=ColumnDraw(bank,random.Random(9),allow_shift=True)
        self.assertEqual(sample._column(22,2,4),([5]*4,{(10,11):(1,2),(12,13):(1,2)}))
        self.assertEqual(sample.shifted,1)
        self.assertEqual(sample._column(22,2,2),([5,5],{(10,11):(1,2)}))
        self.assertEqual(sample.shifted,1)
        for request in ((4,2,2),(22,1,2),(22,2,3),(22,2,6)):
            with self.assertRaises(RuleGap):
                sample._column(*request)

    def test_stage_and_frame_boundaries(self):
        import random
        from banquet_audit import ColumnDraw,draw_inputs
        rng=random.Random(17)
        pool=ColumnDraw([(4,dict(fills={1:[4,4,5]},frames={(5,6):(2,1)},bottom=[7,8],silver={}))],rng)
        self.assertEqual(pool._column(4,1,2),([4,4],{(5,6):(2,1)}))
        self.assertEqual(pool._column(4,6,1),([7],{}))
        self.assertEqual(pool.composed,2)
        for key in ((4,1,1),(22,1,2),(4,2,2)):
            with self.assertRaises(RuleGap):
                pool._column(*key)
        with self.assertRaises(RuleGap):
            ColumnDraw([(4,dict(fills={1:[4,5]},frames={(5,6):(2,1)},bottom=[]))],rng)
        with self.assertRaises(RuleGap):
            draw_inputs(dict(st=4,csr=[1,2]))
