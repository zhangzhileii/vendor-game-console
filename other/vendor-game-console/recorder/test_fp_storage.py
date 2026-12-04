import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from fp_game_archive import game_directory, merge_batch, read_snapshot, write_archive_zip
from manual_har import write_page_har
from fp_game_library import game_rows, publish_staged, published_directory, recover
from fp_game_paths import directory_for
from migrate_fp_archives import migrate
from unittest.mock import patch


GAME = {'site': 'tes-108', 'brand': 'PG', 'externalId': '108', 'name': 'Buffalo Win', 'zh': '美洲野牛'}
SITE = 'http://127.0.0.1:18376'


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'fp'
        self.game = game_directory(self.root, GAME)

    def batch(self, digits, *, asset=b'initial'):
        sid = digits * 32
        parent = self.root / '.fp-pending'
        batch = parent / sid
        bodies = batch / 'bodies'
        bodies.mkdir(parents=True)
        rows = []
        for number, method, path, data in [(1, 'GET', '/assets/first.js', asset), (2, 'POST', '/api/Spin', b'reply')]:
            name = f'bodies/{number:06d}.bin'
            (batch / name).write_bytes(data)
            rows.append(dict(id=number, url='https://game.test' + path, method=method, body=name, size=len(data),
                             mime='application/octet-stream', status=200, state='complete', type='fetch',
                             request_headers=[], response_headers=[]))
        (bodies / '000002.request.bin').write_bytes(asset)
        rows[1]['request_body'] = 'bodies/000002.request.bin'
        (batch / 'websockets.jsonl').write_bytes(b'{"direction":"sent","data":"hello"}\n')
        item = dict(id=sid, state='completed', created='2026-11-26T00:00:00Z', capture_site=SITE,
                    url=SITE + '/', target_game=GAME, fp_window_id=digits.zfill(32), ws_count=1, rows=rows)
        (batch / 'manifest.json').write_text(json.dumps(item), encoding='utf-8')
        write_page_har(batch, rows, item['created'])
        return batch

    def test_parallel_same_game_idempotent_conflicts_snapshot_and_har(self):
        a, b = self.batch('a'), self.batch('b', asset=b'changed')
        (a / 'capture.zip').write_bytes(b'old downloaded zip')
        with ProcessPoolExecutor(3) as executor:
            futures = [executor.submit(merge_batch, self.root, directory) for directory in (a, b, a)]
            [f.result(timeout=35) for f in futures]
        snap = read_snapshot(self.game)
        meta = snap.manifest['fp_archive']
        self.assertEqual(meta['session_ids'], [a.name, b.name])
        self.assertEqual(len(meta['conflicts']), 1)
        self.assertEqual(len(meta['conflicts'][0]['versions']), 2)
        self.assertEqual(meta['file_count'], 4)
        self.assertEqual(snap.manifest['ws_count'], 2)
        self.assertEqual(len(list((self.game / 'bodies').iterdir())), 4)
        self.assertEqual({p.name for p in self.game.iterdir()}, {'manifest.json', 'bodies'})
        rows = snap.manifest['rows']
        self.assertEqual([r['id'] for r in rows], list(range(1, 5)))
        for sid, data in ((a.name, b'initial'), (b.name, b'changed')):
            get, post = (r for r in rows if r['fp_batch_id'] == sid)
            self.assertEqual(post['fp_request_body_sha256'], get['sha256'])
            self.assertEqual((self.game / get['body']).read_bytes(), data)
            self.assertEqual(meta['sessions'][sid]['har_sha256'],
                             hashlib.sha256(((a if sid == a.name else b) / 'network.har').read_bytes()).hexdigest())
        output = io.BytesIO()
        write_archive_zip(self.game, output, include_har=True)
        with zipfile.ZipFile(output) as z:
            self.assertEqual(len([n for n in z.namelist() if n.startswith('bodies/')]), 4)
            entries = json.loads(z.read('network.har'))['log']['entries']
            self.assertEqual([e['fp_batch_id'] for e in entries], [r['fp_batch_id'] for r in rows])
            self.assertEqual(sum(e['request']['bodySize'] > 0 for e in entries), 2)
            events = [json.loads(line) for line in z.read('websockets.jsonl').splitlines()]
            self.assertEqual([e['fp_batch_id'] for e in events], [a.name, b.name])
        snapshot_bytes = snap.raw
        info = (self.game / 'manifest.json').stat()
        merge_batch(self.root, a)
        self.assertEqual(info.st_mtime_ns, (self.game / 'manifest.json').stat().st_mtime_ns)
        c = self.batch('c')
        merge_batch(self.root, c)
        self.assertEqual(snap.raw, snapshot_bytes)
        self.assertEqual(snap.summary['session_ids'], [a.name, b.name])

    def test_converted_archive_receives_next_batch_and_keeps_one_download(self):
        merge_batch(self.root, self.batch('a'))
        converted = self.root / 'Converted' / self.game.name
        converted.parent.mkdir()
        self.game.rename(converted)
        self.assertEqual(game_directory(self.root, GAME), converted)
        self.assertEqual(published_directory(self.root, GAME['site']), converted)
        merge_batch(self.root, self.batch('b'))
        self.assertFalse(self.game.exists())
        self.assertEqual(read_snapshot(converted).summary['session_ids'], ['a'*32, 'b'*32])
        self.assertEqual([r['directory'] for r in game_rows(self.root)], [str(converted)])
        self.game.mkdir()
        (self.game/'manifest.json').write_bytes((converted/'manifest.json').read_bytes())
        self.assertFalse(game_rows(self.root)[0]['downloadable'])
        with self.assertRaisesRegex(ValueError,'多份'):
            game_directory(self.root, GAME)

    def test_invalid_batch_or_changed_sid_never_replaces_existing_index(self):
        a = self.batch('a')
        merge_batch(self.root, a)
        before = (self.game / 'manifest.json').read_bytes()
        b = self.batch('b')
        (b / 'bodies/000002.bin').unlink()
        with self.assertRaisesRegex(ValueError, '不存在'):
            merge_batch(self.root, b)
        (a / 'bodies/000001.bin').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            merge_batch(self.root, a)
        self.assertEqual((self.game / 'manifest.json').read_bytes(), before)
        self.assertTrue((a / 'network.har').is_file())

    def test_corrupt_existing_body_cannot_acknowledge_cleanup(self):
        a = self.batch('a')
        merge_batch(self.root, a)
        snap = read_snapshot(self.game)
        body = self.game / snap.manifest['rows'][0]['body']
        body.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, '正文校验失败'):
            merge_batch(self.root, a)
        self.assertEqual((a / 'bodies/000001.bin').read_bytes(), b'initial')

    def test_append_typed_capture_keeps_legacy_names_and_reuses_digests(self):
        old = self.batch('a')
        with patch('fp_game_archive.WRITE_VERSION', 1):
            merge_batch(self.root, old)
        manifest = self.game / 'manifest.json'
        legacy = read_snapshot(self.game)
        self.assertEqual(legacy.manifest['fp_archive']['version'], 1)
        self.assertNotIn('object_extensions', legacy.manifest['fp_archive'])
        old_paths = [path for _, path in legacy.zip_members() if isinstance(path, Path)]
        old_stats = [(p, p.stat().st_mtime_ns, p.read_bytes()) for p in old_paths]
        merge_batch(self.root, old)
        self.assertEqual(manifest.read_bytes(), legacy.raw)

        webp = b'RIFF\x0c\0\0\0WEBPVP8 ' + b'abcd'
        merge_batch(self.root, self.batch('b', asset=webp))
        merge_batch(self.root, self.batch('c'))
        snap = read_snapshot(self.game)
        meta = snap.manifest['fp_archive']
        self.assertEqual(meta['version'], 2)
        asset = next(r for r in snap.manifest['rows'] if r['fp_batch_id'] == 'b'*32 and r['method'] == 'GET')
        self.assertEqual(asset['body'], 'bodies/' + hashlib.sha256(webp).hexdigest() + '.webp')
        self.assertEqual(meta['object_extensions'], {asset['sha256']: '.webp'})
        self.assertEqual(meta['file_count'], len(old_paths) + 1)
        self.assertEqual(len(list((self.game/'bodies').iterdir())), meta['file_count'])
        self.assertTrue(all(p.stat().st_mtime_ns == ts and p.read_bytes() == raw for p, ts, raw in old_stats))
        out = io.BytesIO()
        write_archive_zip(self.game, out, include_har=True)
        with zipfile.ZipFile(out) as archive:
            self.assertEqual(archive.read(asset['body']), webp)
            self.assertEqual(len(json.loads(archive.read('network.har'))['log']['entries']), 6)
            self.assertEqual(len(archive.read('websockets.jsonl').splitlines()), 3)

    def test_identity_scope_and_unreconstructible_har(self):
        a = self.batch('a')
        manifest = a / 'manifest.json'
        item = json.loads(manifest.read_bytes())
        item['target_game']['brand'] = 'PP'
        manifest.write_text(json.dumps(item))
        with self.assertRaisesRegex(ValueError, '目录不匹配'):
            merge_batch(self.root, a)
        item['target_game']['brand'] = 'PG'
        item['capture_site'] = 'https://example.com'
        manifest.write_text(json.dumps(item))
        with self.assertRaisesRegex(ValueError, '本机工作台'):
            merge_batch(self.root, a)
        item['capture_site'] = SITE
        manifest.write_text(json.dumps(item))
        (a / 'network.har').write_bytes(b'{"log":{"other":"preserve original"}}')
        with self.assertRaisesRegex(ValueError, '源 HAR'):
            merge_batch(self.root, a)
        self.assertFalse((self.game / 'manifest.json').exists())

    def test_project_layout_recovery_history_and_rename(self):
        a = self.batch('a')
        self.assertEqual(recover(self.root), [])
        self.assertFalse(a.exists())
        self.assertEqual(self.game.name, 'PG-美洲野牛')
        self.assertEqual(published_directory(self.root, 'tes-108'), self.game)
        prior = self.game.with_name('PG-原目录名')
        self.game.rename(prior)
        b = self.batch('b')
        publish_staged(self.root, b)
        self.assertFalse(b.exists())
        self.assertEqual(published_directory(self.root, 'tes-108'), prior)
        self.assertEqual(game_rows(self.root)[0]['session_count'], 2)

    def test_abrupt_recorder_exit_recovers_index_once_and_skips_live_owner(self):
        batch=self.batch('a')
        manifest=batch/'manifest.json'
        header=json.loads(manifest.read_bytes())
        rows=header.pop('rows')
        manifest.unlink()
        (batch/'network.har').unlink()
        with (batch/'websockets.jsonl').open('ab') as events:
            events.write(b'{"unfinished":')
        script="""
import json, os, sys
from pathlib import Path
from fp_capture_journal import append, start
folder=Path(sys.argv[1])
header, rows=json.loads(sys.stdin.readline())
stream=start(folder,header)
for row in rows:
    append(stream,row)
append(stream,dict(id=3,state='pending',method='GET',url='https://game.test/late',body=None,size=0))
stream.write(b'{"id":3'); stream.flush()
print('ready',flush=True)
sys.stdin.readline()
os._exit(17)
"""
        with subprocess.Popen([sys.executable,'-c',script,str(batch)],cwd=Path(__file__).parent,
                              stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as child:
            try:
                child.stdin.write(json.dumps([header,rows])+'\n'); child.stdin.flush()
                self.assertEqual(child.stdout.readline().strip(),'ready')
                self.assertEqual(recover(self.root),[])
                self.assertFalse(manifest.exists())
                child.stdin.write('stop\n'); child.stdin.flush()
                self.assertEqual(child.wait(timeout=10),17)
            finally:
                if child.poll() is None:
                    child.kill()
        self.assertEqual(recover(self.root),[])
        self.assertEqual(recover(self.root),[])
        data=read_snapshot(self.game).manifest
        session=data['fp_archive']['sessions'][batch.name]
        self.assertEqual((session['state'],session['end_reason'],session['ws_count']),('error','recorder_interrupted',1))
        self.assertEqual(session['panel_evidence'],[])
        self.assertIsNone(session['protocol_evidence'])
        self.assertNotIn('requests.journal',session['files'])
        self.assertEqual([r['state'] for r in data['rows']],['complete','complete','unavailable'])
        self.assertEqual((self.game/data['rows'][1]['body']).read_bytes(),b'reply')
        output=io.BytesIO()
        snapshot=read_snapshot(self.game)
        snapshot.write_events(output,'websockets.jsonl')
        self.assertEqual(json.loads(output.getvalue())['data'],'hello')
        digest=session['attachments']['websockets.jsonl']
        self.assertTrue(any(p.read_bytes().endswith(b'{"unfinished":') for name,p in snapshot.zip_members() if digest in name))
        self.assertEqual(game_rows(self.root)[0]['archived_windows'][0]['end_reason'],'recorder_interrupted')

    def test_completed_manifest_written_just_before_interruption_keeps_final_evidence(self):
        from fp_capture_journal import start
        batch=self.batch('b')
        final=batch/'manifest.json'
        item=json.loads(final.read_bytes())
        final.replace(batch/'manifest.pending')
        with start(batch,{k:v for k,v in item.items() if k!='rows'}):
            self.assertEqual(recover(self.root),[])
            self.assertFalse(final.exists())
        self.assertEqual(recover(self.root),[])
        saved=read_snapshot(self.game).manifest['fp_archive']['sessions'][batch.name]
        self.assertEqual(saved['state'],'completed')
        self.assertNotIn('end_reason',saved)

    def test_namesakes_get_stable_separate_directories(self):
        other = dict(GAME, externalId='2', site='tes-2', zh=GAME['zh'] + ' ')
        with patch('fp_game_paths.fp_catalog', return_value={GAME['site']: GAME, other['site']: other}):
            self.assertEqual(directory_for(self.root, GAME).name, 'PG-美洲野牛-tes-108')
            self.assertEqual(directory_for(self.root, other).name, 'PG-美洲野牛-tes-2')

    def test_explicit_legacy_migration_preserves_original_bytes_and_identity(self):
        publish_staged(self.root, self.batch('a'))
        legacy = Path(self.tmp.name) / 'captures'
        source = legacy / 'fp-games' / 'PG' / GAME['site']
        source.parent.mkdir(parents=True)
        self.game.rename(source)
        initial = {p.relative_to(source): (p.read_bytes(), p.stat().st_ino) for p in source.rglob('*') if p.is_file()}
        self.assertEqual(recover(self.root), [])
        self.assertEqual(game_rows(self.root), [])
        self.assertEqual(len(migrate(legacy, self.root)), 1)
        self.assertTrue(source.is_dir())
        self.assertFalse(self.game.exists())
        self.game.mkdir()
        (self.game / 'owned.txt').write_text('independent')
        with self.assertRaisesRegex(ValueError, '保留双方'):
            migrate(legacy, self.root, apply=True)
        self.assertTrue(source.is_dir())
        self.assertEqual((self.game / 'owned.txt').read_text(), 'independent')
        (self.game / 'owned.txt').unlink()
        self.game.rmdir()
        migrate(legacy, self.root, apply=True)
        self.assertFalse(source.exists())
        self.assertEqual(migrate(legacy, self.root, apply=True), [])
        self.assertEqual(initial, {p.relative_to(self.game): (p.read_bytes(), p.stat().st_ino)
                                   for p in self.game.rglob('*') if p.is_file()})
        publish_staged(self.root, self.batch('b'))
        self.assertEqual(game_rows(self.root)[0]['session_count'], 2)


if __name__ == '__main__':
    unittest.main()
