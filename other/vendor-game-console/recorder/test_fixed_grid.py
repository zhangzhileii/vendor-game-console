"""通用固定线识别使用合成的三轴游戏，避免依赖任一真实游戏或私有归档。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
import fp_protocol_evidence
from fixed_grid import compile_base, geometry, mechanism, read_lines
from fixed_grid_samples import collect
from ways_engine import CaptureGap, RuleGap
from emitter import verify_native_rules


INFO=dict(mxl=2,cs=[1],ml=[1],wt=dict(mw=5,bw=10,mgw=20,smgw=35))
BUNDLE=dict(bootstrap_origin='https://example.invalid',bootstrap_game='demo',bootstrap_version='v2',game_info={'demo':INFO})
TEXT='A 3-reel, 3-row game with 2 fixed pay lines'
CHART=[[{'3':50},{'3':7},{'3':2}]]


def packet(route,data):
    return dict(method='POST',status=200,url='https://example.invalid/game-api/demo/v2/'+route,_pg_dt=data)


def spin(n,win=False,next_state=1):
    board=[1,1+n%2,1,0,2,2 if n==6 else 1,1 if win else 2,1,2]
    return packet('Spin',dict(si=dict(sid=str(n),psid=str(n),st=1,nst=next_state,cs=1,ml=1,tb=2,tw=7 if win else 0,
        blb=10,blab=8,bl=15 if win else 8,rl=board,wp={'1':[0,3,6]} if win else None,
        rwsp={'1':7} if win else None,lw={'1':7} if win else None)))


def batch(n,*rows):
    return dict(number=n,primary=n==1,window=n,rows=[packet('GameInfo/Get',INFO),*rows])


class GridTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.refs=[dict(path='/9/table.json',paytable=True)]
        self.manifest=dict(entry=dict(path='/9/index.html'),assets=[
            dict(path='/9/'+file,file=file,output_bytes=200,source_sha256='a'*64)
            for file in ['table.json','lines.css','atlas.png']])
        parts=[dict(type='payline_segment',content=['pl1','pl2']),
               dict(type='list',content=['WinFromLeftmost','HighestWinIsPaid']),
               dict(id='symbol_payout_table',content=[dict(icon='wild'),dict(icon='a'),dict(icon='b')])]
        (self.root/'table.json').write_text(json.dumps(dict(data=[dict(segment_content=parts)])))
        (self.root/'lines.css').write_text('.paytable_payline{background-size:60px 30px}'+''.join(
            f'.paytable_payline.pl{i+1}{{background-position:-{30*i}px -0px;width:30px;height:30px}}' for i in range(2)))

    def image(self,alpha=0):
        # 只在内存生成识别测试数据，绝不写入客户端。
        image=Image.new('RGBA',(60,30),(11,11,11,alpha))
        for i in range(3):
            for x,y in [(5+10*i,5),(35+10*i,25-10*i)]:
                image.paste((25,90,216,255),(x-2,y-2,x+3,y+3))
        return image

    def compile(self,batches):
        self.audit={}
        steps=[]
        with patch('PIL.Image.open',side_effect=lambda _:self.image()):
            model,_=compile_base(self.root,self.manifest,BUNDLE,(CHART,TEXT,self.refs),batches,self.audit,steps,None)
        return verify_native_rules(model,steps,self.audit['training_steps'])

    def test_other_geometry_and_real_typescript(self):
        self.assertEqual(geometry(TEXT),(3,3,2))
        self.assertIn('成组',mechanism('adjacent symbols',[]))
        result=self.compile([batch(1,spin(1,True),spin(2)),batch(2,spin(3),spin(4,True),spin(4,True),spin(6))])
        self.assertEqual(self.audit['line_paths'],[[0,3,6],[2,4,6]])
        self.assertEqual(self.audit['holdout_batch'],1)
        self.assertEqual(self.audit['batches'][1]['duplicate'],1)
        self.assertEqual(self.audit['verified_steps'],5)
        self.assertEqual(result['rule_boards']['full_screens'],2)
        self.assertEqual(result['rule_boards']['lines'],2)
        self.assertTrue(result['passed'])

    def test_opaque_background_and_missing_vs_unreadable(self):
        with patch('PIL.Image.open',side_effect=lambda _:self.image(255)):
            self.assertEqual(read_lines(self.root,self.manifest,list(self.refs),(3,3,2))[0][1],[2,4,6])
        with patch('PIL.Image.open',side_effect=lambda _:Image.new('RGBA',(60,30))):
            with self.assertRaises(RuleGap) as error:
                read_lines(self.root,self.manifest,list(self.refs),(3,3,2))
            self.assertNotIsInstance(error.exception,CaptureGap)
        self.manifest['assets'].pop()
        with self.assertRaises(CaptureGap):
            read_lines(self.root,self.manifest,list(self.refs),(3,3,2))

    def test_conflicts_and_missing_samples(self):
        with self.assertRaisesRegex(RuleGap,'冲突'):
            collect([batch(1,spin(1)),batch(2,spin(1,True))],BUNDLE,{})
        with self.assertRaises(CaptureGap):
            collect([batch(1,spin(1),spin(2))],BUNDLE,{})
        changed=batch(3,spin(5))
        changed['rows'][0]=packet('GameInfo/Get',dict(INFO,cs=[2]))
        excluded=dict(number=4,excluded='版本冲突',read_rows=lambda:self.fail('禁止读取已排除版本'))
        audit={}
        one=batch(1,spin(1),spin(2,True))
        two=batch(2,spin(3),spin(4,True))
        two['window']=one['window']
        rows,_=collect([one,two,changed,excluded],BUNDLE,audit)
        self.assertEqual(len(rows),4)
        self.assertIsNone(audit['holdout_batch'])
        self.assertIn('配置不同',audit['batches'][2]['excluded'])

    def test_history_can_train_but_never_replace_current_holdout(self):
        old=dict(batch(1,spin(1,True),spin(2)),supplemental=True)
        report={}
        rows,split=collect([old,batch(2,spin(3,True),spin(4))],BUNDLE,report)
        self.assertEqual(report['supplemental_steps'],2)
        self.assertEqual({s[1] for s in rows[split:]},{2})
        with self.assertRaisesRegex(CaptureGap,'当前工作单'):
            collect([old,batch(2,spin(3,True),spin(4,True))],BUNDLE,{})

    def test_never_close_bonus_across_windows(self):
        action=packet('Gesture/Select',dict(si=dict(sid='5',psid='1',st=32,nst=1)))
        for own_window in [True,False]:
            one=batch(1,spin(1,True,32),spin(2))
            two=batch(2,spin(3,True),spin(4))
            (one if own_window else two)['rows'].insert(2,action)
            report={}
            collect([one,two],BUNDLE,report)
            self.assertEqual(len(report['closed_rewards']),int(own_window))
            self.assertEqual(len(report['open_rewards']),int(not own_window))

    def test_holdout_mismatch_is_adapter_gap(self):
        wrong=spin(1,True)
        wrong['_pg_dt']['si']['lw']['1']=6
        with self.assertRaisesRegex(RuleGap,'独立计奖不符') as problem:
            self.compile([batch(1,wrong,spin(2)),batch(2,spin(3,True),spin(4))])
        self.assertNotIsInstance(problem.exception,CaptureGap)
