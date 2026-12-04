"""以独立 Python 检查已发旧版、篡改拒绝、冷进程取码和回退。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fp_adapter_snapshot as snapshots
import fp_live_revision as live
from fp_snapshot_workers import SnapshotWorkers


class SnapshotCases(unittest.TestCase):
    def test_settlement_rejects_release_change(self):
        with patch.object(live, 'needs_pinned_check', return_value=True), patch.object(
                live, '_published_group') as group, patch.object(live, 'published') as stamp:
            group.return_value.run.return_value = {'row': 17}
            stamp.return_value = 'old'
            self.assertEqual(live.settlement_check('f', {}, 1, 1, 'old'), {'row': 17})
            stamp.side_effect = ['old', 'new']
            self.assertIsNone(live.settlement_check('f', {}, 1, 1, 'old'))
            stamp.side_effect = None
            group.return_value.run.side_effect = TimeoutError()
            self.assertIsNone(live.settlement_check('f', {}, 1, 1, 'old'))

    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        source=Path(__file__).resolve().parents[1]
        self.root=Path(self.tmp.name)/"test-root"
        self.marker=self.root/"instance/worklist/verified-adapter-revision.txt"
        for actual in snapshots.members(source):
            target=self.root/actual.relative_to(source)
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(actual,target)
        self.digest=lambda: snapshots.revision(self.root)
        self.pool=None
        self.addCleanup(self.stop)

    def stop(self):
        if self.pool:
            self.pool.close()
            self.pool=None

    def activate(self):
        stamp=self.digest()
        return stamp,snapshots.activate(self.root,self.marker,stamp)

    def check(self,folder,stamp):
        self.pool=SnapshotWorkers(folder,stamp,self.marker)
        game=json.dumps({"site":"tes-58","brand":"PG","externalId":"58"})
        args=(self.root,game,"window","batch",None)
        return self.pool.run((args,[],[],2,1),20.)

    def test_unpublished_tree_change_does_not_affect_fresh_or_warm_worker(self):
        private=self.root/"instance/wallet-demo/unused.sqlite"
        private.parent.mkdir(parents=True)
        private.write_bytes(b"test wallet")
        (self.root/"converter/lib/private-run.json").write_bytes(b"{}")
        source=self.root/"recorder/fp_protocol_evidence.py"
        text=source.read_text(encoding="utf8")
        phrase="请从大厅完整打开游戏，等待原版数字入口 HTML。"
        self.assertIn(phrase,text)
        source.write_text(text.replace(phrase,"已发布的测试入口"),encoding="utf8")
        stamp,folder=self.activate()
        self.assertTrue((folder/"converter/lib/mahjong_ways2_schema.json").is_file())
        self.assertTrue((folder/"recorder/protocol/super_ace_schema.json").is_file())
        self.assertTrue((folder/"recorder/fp-workspace-websocket.js").is_file())
        self.assertTrue((folder/"tes-catalog.json").is_file())
        self.assertFalse((folder/"instance").exists())
        self.assertFalse((folder/"converter/lib/private-run.json").exists())
        source.write_text("raise RuntimeError('未发布正在开发的版本')\n",encoding="utf8")
        report=self.check(folder,stamp)
        self.assertEqual(report["issue"],"已发布的测试入口")
        self.assertEqual(report["recheck_source_revision"],stamp)
        self.assertEqual((report["window_id"],report["batch_id"]),("window","batch"))
        # 已启动的进程也不能继续使用被改动的静态模板。
        changed=folder/"converter/lib/mahjong_ways2_schema.json"
        changed.write_bytes(changed.read_bytes()+b" ")
        args=(self.root,json.dumps({"site":"tes-58","brand":"PG"}),"window","batch",None)
        with self.assertRaises(RuntimeError):
            self.pool.run((args,[],[],2,2),20.)

    def test_recording_parent_bypasses_mutable_analysis_and_fails_closed_if_snapshot_disappears(self):
        marker = self.marker
        with patch.object(live,"MARKER", marker), patch.object(live,"_live_recorder",False), \
             patch.object(live,"_verified_legacy",None), patch.object(live,"_saw_release",False):
            stamp,folder=self.activate()
            self.assertFalse(live.needs_pinned_check(stamp))
            live.enable_published_workers()
            self.assertTrue(live.needs_pinned_check(stamp))
            from fp_protocol_evidence import ProtocolEvidence
            with patch.object(live,"LOADED",stamp):
                cap=ProtocolEvidence(self.root,{"site":"tes-58","brand":"PG"},"window","batch",None)
                with patch.object(cap,"_analyze",side_effect=AssertionError("使用了未发布的工作树")):
                    proof=cap.analyze(2,0,[],force=False)
                self.assertEqual(proof["recheck_source_revision"],stamp)
            if live._pinned:
                live._pinned.close()
                live._pinned=None
            # 同一已发布标记却没有对应快照时必须拒绝；临时释放目录中没有可导入的代码。
            other = marker.parent/"missing"/marker.name
            other.parent.mkdir()
            other.write_text(stamp,encoding="ascii")
            with patch.object(live,"MARKER",other):
                self.assertTrue(live.needs_pinned_check(stamp))
                with patch.object(live,"legacy_digest",return_value="a"*64):
                    with self.assertRaises(live.RevisionChanged):
                        live.recheck(cap,stamp,2,0,[],timeout=4)
            marker.unlink()
            self.assertTrue(live.needs_pinned_check(live.published()))

    def test_rejected_candidate_and_rollback(self):
        first,first_dir=self.activate()
        schema=self.root/"converter/lib/mahjong_ways2_schema.json"
        schema.write_bytes(schema.read_bytes()+b" ")
        second=self.digest()
        self.assertNotEqual(first,second)
        with self.assertRaises(snapshots.SnapshotError):
            snapshots.activate(self.root,self.marker,first)
        self.assertEqual(self.marker.read_text().strip(),first)
        _,second_dir=self.activate()
        self.assertTrue(first_dir.is_dir())
        snapshots.verify(first_dir, first)
        # 通过发布指针回退已经验证并且内容完全一致的原版。
        snapshots.point_to(self.marker,first)
        self.assertEqual(self.marker.read_text().strip(),first)
        (second_dir/"recorder/evil.pyc").write_bytes(b"invalid")
        with self.assertRaises(snapshots.SnapshotError):
            snapshots.point_to(self.marker,second)
        self.assertEqual(self.marker.read_text().strip(),first)
        with self.assertRaises(snapshots.SnapshotError):
            snapshots.verify(first_dir,second)

    def test_legacy_marker_requires_matching_old_tree_and_missing_snapshot_fails(self):
        with patch.object(live,"MARKER", self.marker),patch.object(live,"_worker_root",None):
            old=live.legacy_digest()
            live.verify_source(old)
            latest=self.digest()
            self.assertNotEqual(old,latest)
            with self.assertRaises(live.RevisionChanged):
                live.verify_source(latest)
            path=self.root/"recorder/fp_protocol_evidence.py"
            path.write_bytes(path.read_bytes()+b"\n")
            with self.assertRaises(live.RevisionChanged):
                live.verify_source(old)

if __name__ == "__main__":
    unittest.main()
