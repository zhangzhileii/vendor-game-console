"""规则页与赔付表可以复用，版本冲突或原件损坏时只补缺项。"""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest

from fp_protocol_evidence import SavedPanels
from fp_saved_panels import saved_loads


class SavedPanelTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)
        (self.folder/'bodies').mkdir()
        self.target=dict(site='tes-98',brand='PG',externalId='98')
        batch,window='a'*32,'b'*32
        docs=[('index.html?l=en',b'<html>98</html>'),('assets/main/index.123.js',b'window.game=98'),
              ('rules.json',json.dumps({'GameRules':{'features':'Three symbols win on a payline.'}}).encode()),
              ('pay.json',b'{"data":[{"segment_content":[{"id":"symbol_payout_table","content":[{"value":{"table":[{"3":5}]}}]}]}]}')]
        self.rows=[]
        for i,(path,data) in enumerate(docs,1):
            sha=sha256(data).hexdigest()
            file='bodies/'+sha+'.bin'
            (self.folder/file).write_bytes(data)
            self.rows.append(dict(id=i,fp_row_id=i,fp_rule_entry_row=1,fp_batch_id=batch,
                                  type='document' if i==1 else 'fetch',method='GET',status=200,size=len(data),
                                  started='2026-11-28T10:00:00+00:00',url='https://game.test/98/'+path,
                                  sha=sha,sha256=sha,body=file))
        self.events={k:dict(kind=k,batch_id=batch,window_id=window,game_id='tes-98',entry_row=1,
                            content_sha256=sha256(k.encode()).hexdigest(),observed_at='2026-11-28T10:00:02+00:00')
                     for k in ('rules','paytable')}
        session=dict(state='completed',fp_window_id=window,panel_evidence=list(self.events.values()))
        (self.folder/'manifest.json').write_text(json.dumps(dict(target_game=self.target,rows=self.rows,
            fp_archive=dict(sessions={batch:session}))),encoding='utf8')

    def lookup(self,rows,previous=False):
        cache=SavedPanels(None,self.target)
        if previous:
            cache.previous=[(self.folder,self.rows[0],self.rows,self.events,{})]
        else:
            cache.saved=saved_loads(self.folder,self.target)
        return cache.resolve(rows[0],rows,dict(entry=dict(path='/98/index.html'),assets=[]),self.folder)

    def test_reload_and_new_recorder_reuse_real_files(self):
        for previous in (False,True):
            assets,events,_=self.lookup(self.rows[:2],previous)
            self.assertEqual(set(events),{'rules','paytable'})
            self.assertEqual({a['source_sha256'] for a in assets},{r['sha'] for r in self.rows[2:]})
            self.assertTrue(all(e['source_batch']=='a'*32 for e in events.values()))

    def test_preloaded_files_prove_material_only(self):
        manifest=self.folder/'manifest.json'
        data=json.loads(manifest.read_bytes())
        data['fp_archive']['sessions']['a'*32]['panel_evidence']=[]
        manifest.write_text(json.dumps(data),encoding='utf8')
        assets,events,_=self.lookup(self.rows[:2])
        self.assertEqual({a['path'] for a in assets},{'/98/rules.json','/98/pay.json'})
        self.assertEqual(events,{})
        changed={**self.rows[1],'sha':'f'*64}
        self.assertEqual(self.lookup([self.rows[0],changed])[:2],([],{}))

    def test_warm_shared_loader_requires_an_unambiguous_intact_game_script(self):
        entry, main = self.rows[:2]
        loader = dict(main, id=8, url='https://game.test/shared/loader.v3.js')
        cache = SavedPanels(None, self.target)
        cache.previous = [(self.folder, entry, [*self.rows, loader], self.events, {})]
        manifest = dict(entry=dict(path='/98/index.html'), assets=[])
        def panels(rows):
            return cache.resolve(rows[0], rows, manifest, self.folder)[1]
        self.assertEqual(set(panels([entry, loader])), {'rules', 'paytable'})
        def scripts(rows):
            return [a for a in cache.resolve(entry,rows,manifest,self.folder)[0] if a['path'].endswith('.js')]
        saved,=scripts([entry,loader])
        self.assertEqual(saved['source_sha256'],main['sha'])
        self.assertTrue(Path(saved['file']).is_file())
        self.assertFalse(scripts([entry,dict(loader,sha='e'*64)]))
        self.assertFalse(scripts([entry,loader,dict(main,status=404,size=0)]))
        self.assertFalse(panels([entry, dict(loader, sha='e'*64)]))
        self.assertFalse(panels([entry, loader, dict(main, size=0, status=503)]))
        alternate = dict(main, url='https://game.test/98/assets/main/index.456.js')
        cache.previous.append((self.folder, entry, [entry, alternate, loader], self.events, {}))
        self.assertFalse(panels([entry, loader]))
        cache.previous.pop()
        (self.folder/main['body']).write_bytes(b'x' * main['size'])
        self.assertFalse(panels([entry, loader]))

    def test_version_language_and_missing_identity(self):
        entry,main=self.rows[:2]
        for rows in ([entry],[entry,{**main,'sha':'f'*64}],[{**entry,'url':entry['url'].replace('=en','=zh')},main],
                     [entry,{**main,'url':main['url'].replace('123','456')}]):
            self.assertFalse(self.lookup(rows)[1])

    def test_two_rule_files_must_have_been_seen_together(self):
        common=dict(self.rows[2],id=5,url='https://game.test/98/common.json')
        cache=SavedPanels(None,self.target)
        entry=self.rows[0]
        second={**self.events['rules'],'batch_id':'c'*32}
        cache.previous=[(self.folder,entry,self.rows,self.events,{}),
                        (self.folder,entry,[*self.rows[:2],common],{'rules':second},{})]
        manifest=dict(entry=dict(path='/98/index.html'),assets=[])
        self.assertNotIn('rules',cache.resolve(entry,self.rows[:2],manifest,self.folder)[1])
        cache.previous[-1]=(self.folder,entry,[*self.rows,common],{'rules':second},{})
        files,events,_=cache.resolve(entry,self.rows[:2],manifest,self.folder)
        self.assertEqual(events['rules']['source_batch'],second['batch_id'])
        self.assertEqual({a['path'] for a in files},{'/98/rules.json','/98/common.json','/98/pay.json'})

    def test_same_version_paytable_recovers_only_the_line_styles_and_matching_atlas(self):
        from PIL import Image
        batch='a'*32
        def append(name,body):
            number=len(self.rows)+1
            digest=sha256(body).hexdigest()
            file='bodies/'+digest+'.bin'
            (self.folder/file).write_bytes(body)
            self.rows.append({**self.rows[-1],'id':number,'fp_row_id':number,'sha':digest,'sha256':digest,
                              'url':'https://game.test/98/'+name,'size':len(body),'body':file})
        append('chart.123.css',b'.paytable_payline{background-size:9px 8px}.paytable_payline.payline_01{width:7px}')
        for name,size in [('chart.abc.png',(9,8)),('symbol.def.png',(12,10))]:
            buffer=BytesIO()
            Image.new('RGB',size).save(buffer,'PNG')
            append(name,buffer.getvalue())
        manifest=self.folder/'manifest.json'
        data=json.loads(manifest.read_bytes())
        data['rows']=self.rows
        self.assertIn(batch,data['fp_archive']['sessions'])
        manifest.write_text(json.dumps(data),encoding='utf8')
        assets,_,_=self.lookup(self.rows[:2])
        charts={a['path'].split('/')[-1] for a in assets}
        self.assertEqual(charts,{'rules.json','pay.json','chart.123.css','chart.abc.png'})
        changed={**self.rows[4],'sha':'f'*64}
        self.assertNotIn('chart.123.css',{a['path'].split('/')[-1] for a in self.lookup([*self.rows[:2],changed])[0]})

    def test_only_bad_or_replaced_material_needs_recapture(self):
        failed={**self.rows[-1],'status':404,'size':0}
        self.assertEqual(set(self.lookup([*self.rows[:2],failed])[1]),{'rules'})
        (self.folder/self.rows[-1]['body']).write_bytes(b'broken')
        self.assertEqual(set(self.lookup(self.rows[:2])[1]),{'rules'})
