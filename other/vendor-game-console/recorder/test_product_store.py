"""只在临时目录验证单款合并、冲突保护和崩溃恢复。"""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'converter'))
import product_store as store
from normalize_product import normalize


class ProductMerge(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()/'completed'
        self.game=dict(id='tes-999',brand='PG',externalId='999',name='同名测试')
        self.live=store.canonical(self.root,self.game)

    def make(self,value='a',rank=1):
        base=store.begin(self.root,self.game)
        p=store.directory(self.root.parent/'candidate')
        store.directory(p/'docs')
        store.write(p/'docs/逐局验收.json',dict(result=value))
        store.write(p/'docs/转换结果.json',dict(game=self.game,archiveRevision=value,source_site='fp'))
        (p/(value+'.ts')).write_text(value)
        files=[dict(path=f.relative_to(p).as_posix(),bytes=f.stat().st_size,sha256=store.digest(f))
               for f in sorted(p.rglob('*')) if f.is_file()]
        data=dict(kind=store.KINDS[rank],game=self.game,publication_ready=False,files=files)
        if rank==2:
            data.update(brand='PG',external_id='999',capture_game_id=self.game['id'],source_site='fp',
                        archive_revision=value,name_zh=self.game['name'],game_code='demo',
                        source_sha256=hashlib.sha256(json.dumps(files,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest())
        store.write(p/store.NAMES[rank],data)
        return store.stage(p,self.root,self.game,base,value)

    def test_merge_all_modes_history_repeat_and_conflict(self):
        for i,rank in enumerate((0,1,2)):
            self.assertEqual(store.merge(self.root,self.make(str(i),rank)),self.live)
            self.assertEqual(list(self.live.parent.iterdir()),[self.live])
        head=store.describe(self.live)['hash']
        self.assertEqual(store.merge(self.root,self.make('2',2)),self.live)
        with self.assertRaisesRegex(ValueError,'降级'):
            store.merge(self.root,self.make('loss',1))
        stale=self.make('stale',2)
        store.merge(self.root,self.make('new',2))
        self.assertFalse((self.live/'2.ts').exists())
        self.assertTrue((store.version_path(store.history(self.root),head)/'2.ts').exists())
        with self.assertRaisesRegex(ValueError,'冲突'):
            store.merge(self.root,stale)
        self.assertTrue(stale.exists())

    def test_interrupted_before_or_after_commit(self):
        store.merge(self.root,self.make())
        p=self.make('b')
        store.merge(self.root,p,job=2)
        store.recover(self.root,{})
        self.assertTrue((self.live/'a.ts').exists())
        store.merge(self.root,p,job=2)
        store.recover(self.root,{'2':store.describe(self.live)['hash']})
        self.assertTrue((self.live/'b.ts').exists())

    def test_tamper_and_revision_change(self):
        store.merge(self.root,self.make())
        p=self.make('b')
        with self.assertRaisesRegex(ValueError,'修订'):
            store.merge(self.root,p,revision='other')
        (self.live/'a.ts').write_text('keep')
        with self.assertRaisesRegex(ValueError,'本地改动'):
            store.merge(self.root,p)
        self.assertEqual((self.live/'a.ts').read_text(),'keep')

    def test_locked_destination_restores_old(self):
        store.merge(self.root,self.make())
        p=self.make('b')
        rename=Path.rename
        def fail(path,target):
            if path==p:
                raise PermissionError('locked')
            return rename(path,target)
        with patch.object(Path,'rename',fail),self.assertRaises(PermissionError):
            store.merge(self.root,p)
        self.assertTrue((self.live/'a.ts').exists())
        self.assertTrue(p.exists())

    def test_normalize_legacy_jobs_and_repeat(self):
        store.merge(self.root,self.make())
        old=self.live.with_name(self.live.name+'-普通局-123')
        other=self.make('b',2)
        self.live.rename(old)
        other.rename(self.live)
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript('CREATE TABLE conversion_jobs(id,game_id,status,output,delivery_sha256);CREATE TABLE gtt_publications(conversion_id,status);')
        for i,path in enumerate([old,self.live]):
            db.execute('INSERT INTO conversion_jobs VALUES(?,?,?,?,?)',(i,self.game['id'],'success','completed/FP/'+path.name,store.describe(path)['hash']))
        db.commit()
        for _ in range(2):
            normalize(self.root,db,self.game['id'])
        self.assertEqual(list(self.live.parent.iterdir()),[self.live])
        self.assertEqual(db.execute('SELECT DISTINCT output FROM conversion_jobs').fetchall(),[('completed/FP/'+self.live.name,)])
