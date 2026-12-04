"""验证增量转换继承旧证据且不混用冲突版本。只在临时目录生成测试数据。"""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

BASE = Path(__file__).resolve().parents[1]/'converter'
sys.path[:0] = [str(BASE),str(BASE/'lib')]
import incremental as inc
import product_store as store


class Incremental(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.old = dict(path=self.root/'old',hash='a'*64,files={})
        self.new = dict(path=self.root/'new',hash='b'*64,files={})
        self.raw = self.root/'raw'
        self.raw.mkdir()
        self.entries = []
        for path,body in [('18/index.html',b'entry'),('18/assets/main/index.one.js',b'loader'),
                          ('18/help.json',b'{"help":1}')]:
            sha = self.put(self.old,'frontend/'+path,body)
            self.entries.append(dict(path=path,source='https://example.invalid/'+path,source_sha256=sha,
                                     sha256=sha,source_size=len(body)))
        for item in (self.old,self.new):
            self.put(item,inc.INDEX,dict(resources=self.entries))
            self.put(item,inc.REPORT,dict(acceptance={'local_playable':'passed'}))
        self.fresh = dict(entry=dict(origin='https://example.invalid',path='/18/index.html'),
                          assets=[dict(origin='https://example.invalid',path='/'+r['path'],source_sha256=r['sha256'],
                                       output_bytes=r['source_size']) for r in self.entries[:2]])
        self.result = dict(resource_issues=[dict(origin='https://example.invalid',path='/18/help.json',kind='needs_capture'),
                                            dict(origin='https://example.invalid',path='/18/missing.json',kind='needs_capture')])

    def put(self,item,name,body):
        f=item['path']/name
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_bytes(body if isinstance(body,bytes) else json.dumps(body).encode())
        item['files'][name]=store.digest(f)
        return item['files'][name]

    def combine(self):
        store.write(self.raw/'offline-assets.json',self.fresh)
        return inc.combine_assets(self.old,self.raw,self.root,self.result,())

    def test_union_before_validation(self):
        self.fresh['assets'].append(dict(origin='https://example.invalid',path='/18/new.json',
                                         source_sha256='b'*64,output_bytes=1))
        r=self.combine()
        self.assertEqual(r['restored_assets'],['/18/help.json'])
        self.assertEqual(r['added_assets'],['/18/new.json'])
        entry=store.read(self.raw/'offline-assets.json')['assets'][-1]
        self.assertEqual((self.raw/entry['file']).read_bytes(),b'{"help":1}')
        self.assertEqual([i['path'] for i in self.result['resource_issues']],['/18/missing.json'])

    def test_conflicting_resource_or_unidentified_version(self):
        self.fresh['assets'][1]['source_sha256']='b'*64
        with self.assertRaisesRegex(inc.MergeConflict,'两个|内容不同'):
            self.combine()
        self.fresh['assets'].pop()
        with self.assertRaisesRegex(inc.MergeConflict,'主脚本'):
            self.combine()

    def test_old_file_tampering(self):
        (self.old['path']/'frontend/18/help.json').write_bytes(b'{}')
        with self.assertRaisesRegex(inc.MergeConflict,'变化'):
            self.combine()

    def test_passed_menu_and_resources_cannot_disappear(self):
        self.put(self.new,inc.INDEX,dict(resources=self.entries[:2]))
        with self.assertRaisesRegex(inc.MergeConflict,'缺失'):
            inc.guard(self.old,self.new)
        self.put(self.new,inc.INDEX,dict(resources=self.entries))
        self.put(self.old,inc.REPORT,dict(service_check=dict(menuAssets={'rules':{'status':'passed'}})))
        with self.assertRaisesRegex(inc.MergeConflict,'menu.rules'):
            inc.guard(self.old,self.new)

    def test_recheck_cannot_lose_verified_stage_or_publication_eligibility(self):
        self.put(self.old,inc.REPORT,dict(checks={'service':'passed'},publication_ready=True))
        self.put(self.new,inc.REPORT,dict(checks={'service':'skipped'},publication_ready=True))
        with self.assertRaisesRegex(inc.MergeConflict,'checks.service'):
            inc.guard(self.old,self.new)
        self.put(self.new,inc.REPORT,dict(checks={'service':'passed'},publication_ready=False))
        with self.assertRaisesRegex(inc.MergeConflict,'publication_ready'):
            inc.guard(self.old,self.new)

    def test_rule_union_preserves_old_leaves_and_rejects_conflict(self):
        self.put(self.old,'instance/service.json',dict(id='demo'))
        config=dict(family='fixed',implementation='lines',game_id='demo',paytable={'2':{'3':5,'4':10}},lines=[[0,1,2]])
        self.put(self.old,'instance/config/demo.json',config)
        trial={**config,'paytable':{2:{3:5,5:20}}}
        report=dict(inherited_rules=[])
        inc.combine_rules(self.old,trial,report)
        self.assertEqual(json.loads(json.dumps(trial['paytable'])),{'2':{'3':5,'4':10,'5':20}})
        self.assertEqual(report['inherited_rules'],['paytable.2.4'])
        trial['paytable'][2][3]=99
        with self.assertRaisesRegex(inc.MergeConflict,'paytable.2.3'):
            inc.combine_rules(self.old,trial,report)

    def test_numbered_lines_only_extend_and_filled_keys_are_audited(self):
        self.put(self.old,'instance/service.json',dict(id='demo'))
        model=dict(game_id='demo',family='lines',implementation='lines',lines=[[0,1,2],[3,4,5]])
        self.put(self.old,'instance/config/demo.json',model)
        trial={**model,'lines':[[0,1,2]]}
        audit=dict(inherited_rules=[])
        inc.combine_rules(self.old,trial,audit)
        self.assertEqual(trial['lines'],model['lines'])
        self.assertEqual(audit['inherited_rules'],['lines.2'])
        trial['lines'].reverse()
        with self.assertRaisesRegex(inc.MergeConflict,'支付线'):
            inc.combine_rules(self.old,trial,audit)

    def test_old_interactive_action_must_survive(self):
        key='backend/fixtures/client-protocol.ts'
        prefix=b'export const clientProtocol: Record<string, any> = '
        self.put(self.old,key,prefix+b'{"selectionPath":"/choose"};')
        self.put(self.new,key,prefix+b'{};')
        with self.assertRaisesRegex(inc.MergeConflict,'selectionPath'):
            inc.guard(self.old,self.new)

    def test_replay_is_cumulative_and_cannot_be_skipped(self):
        first=dict(steps=[{'x':1},{'x':2}],split=1)
        second=dict(steps=[{'x':3},{'x':4}],split=1)
        self.put(self.old,inc.REGRESSION+inc.group_hash(first)+'.json',first)
        audit=dict(typescript=dict(passed=True),training_steps=1)
        for item in (self.old,self.new):
            self.put(item,inc.REPORT,audit)
            self.put(item,inc.SAMPLES,('export const normalSpins = '+json.dumps(second['steps'])+';').encode())
        with self.assertRaisesRegex(inc.MergeConflict,'历史验算'):
            inc.guard(self.old,self.new)
        report=dict(parent=self.old['hash'],regressions=[])
        with patch.object(inc.subprocess,'run',return_value=SimpleNamespace(returncode=1,stdout=b'{"passed":false}')):
            with self.assertRaisesRegex(inc.MergeConflict,'未通过'):
                inc.verify_previous(self.old,self.new['path'],report,second)
        with patch.object(inc.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=b'{"passed":true,"compared":2}')) as run:
            inc.verify_previous(self.old,self.new['path'],report,second)
            self.assertEqual(run.call_count,2)
        self.put(self.new,inc.REPORT,dict(**audit,incremental=report))
        name=inc.REGRESSION+inc.group_hash(first)+'.json'
        self.new['files'][name]=store.digest(self.new['path']/name)
        self.assertEqual(inc.guard(self.old,self.new)['regression_steps'],4)
        self.assertEqual(len(list((self.new['path']/inc.REGRESSION).iterdir())),1)
        del self.new['files'][name]
        with self.assertRaisesRegex(inc.MergeConflict,'未保留'):
            inc.guard(self.old,self.new)
