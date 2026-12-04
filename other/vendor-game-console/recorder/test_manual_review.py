"""验证交互转换的逐项授权、产物和重试断点。"""
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'converter'),str(ROOT/'converter/lib')]
from manual_review import DecisionRequired, ManualReview, deliver_manual, export_partial_sources


class ManualConversionTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name).resolve()
        self.events=[]
        self.state=dict(archiveRevision='rev-a',phase='client',progress=16,checks={'client':'running'},
                        verification_stage='preflight',game=dict(id='tes-40',externalId='40',brand='PG',name='测试游戏'))

    def review(self, allowed=()):
        return ManualReview(allowed,self.state,lambda kind,**event:self.events.append(event),self.base/'cache.json')

    def test_two_decisions_preserve_each_reason_and_real_files(self):
        def check(review):
            review.gap_list('asset','资源核对',['a.png 缺失','b.png 缺失'])
        with self.assertRaises(DecisionRequired) as first:
            check(self.review())
        first_id=first.exception.decision['id']
        with self.assertRaises(DecisionRequired) as second:
            check(self.review([first_id]))
        second_id=second.exception.decision['id']
        self.assertNotEqual(first_id,second_id)
        review=self.review([first_id,second_id])
        check(review)
        rows=[]
        for path,body in [('/40/game.js',b'console.log(1)'),('/41/other.js',b'wrong-game'),
                          ('/40/wallet/private.js',b'private'),('/40/secret.js',b'player-secret')]:
            rows.append(dict(url='https://test.invalid'+path,method='GET',status=200,mime='text/javascript',
                             resource_type='script',size=len(body),has_body=True,read=lambda body=body:body))
        raw=self.base/'raw'
        raw.mkdir()
        with self.assertRaises(DecisionRequired) as third:
            export_partial_sources(rows,raw,self.state['game'],'',{b'player-secret'},review)
        review=self.review([first_id,second_id,third.exception.decision['id']])
        check(review)
        export_partial_sources(rows,raw,self.state['game'],'',{b'player-secret'},review)
        dest=deliver_manual(self.base,self.base/'completed/FP/test-game',self.state,review)
        result=json.loads((dest/'人工放行清单.json').read_bytes())
        self.assertEqual(len(result['skipped']),3)
        self.assertEqual(result['components'],dict(frontend=True,calculation=False,launch_script=False))
        self.assertFalse((dest/'GTT交付清单.json').exists())
        self.assertEqual(len(list((dest/'frontend/objects').iterdir())),1)
        for file in result['files']:
            self.assertEqual(hashlib.sha256((dest/file['path']).read_bytes()).hexdigest(),file['sha256'])

    def test_later_decisions_reuse_only_the_same_checked_service_and_revision(self):
        product=self.base/'product'
        product.mkdir()
        source=product/'game.ts'
        source.write_text('1')
        calls=[]
        def run():
            calls.append(1)
            return {'compute':'passed','n':len(calls)}
        first=self.review().service_result(product,run)
        self.assertEqual(first,self.review(['service-rules']).service_result(product,run))
        source.write_text('2')
        self.assertEqual(self.review(['service-rules']).service_result(product,run)['n'],2)
        self.state['archiveRevision']='rev-b'
        self.assertEqual(self.review(['service-rules']).service_result(product,run)['n'],3)

    def test_missing_entry_requires_approval_and_keeps_one_attributable_window(self):
        from fp_sources import select_rows
        from ways_engine import CaptureGap
        sid='a'*32
        sha='b'*64
        header={'fp_archive':{'version':1,'session_ids':[sid]},'target_game':{'site':'tes-40','brand':'PG','externalId':'40'},
                'rows':[dict(fp_batch_id=sid,url='https://test.invalid/40/client.js',type='script',method='GET',state='complete',
                             status=200,body='bodies/'+sha+'.bin',sha256=sha,size=16)]}
        with self.assertRaises(CaptureGap):
            select_rows(header,self.base)
        notes=[]
        selected,info=select_rows(header,self.base,review_selection=notes.extend)
        self.assertTrue(info['partial_only'])
        self.assertEqual(selected,header['rows'])
        self.assertIn('缺少可核验的游戏启动 HTML', notes[0])
        header['rows'][0]['url']='https://test.invalid/41/client.js'
        with self.assertRaisesRegex(ValueError,'没有可归属'):
            select_rows(header,self.base,review_selection=notes.extend)
