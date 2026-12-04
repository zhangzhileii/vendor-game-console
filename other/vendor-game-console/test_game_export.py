import tempfile
import unittest
import zipfile
from pathlib import Path

from export_game import export


class GameExportTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / 'game'
        self.target = Path(directory.name) / '移交'
        self.target.mkdir()
        (self.root / 'fp' / '空目录').mkdir(parents=True)
        self.file = self.root / 'fp' / '记录.bin'
        self.file.write_bytes(bytes(range(256)))
        (self.root / '.批次').write_text('已保存', encoding='utf8')

    def test_round_trip(self):
        result = export(self.root, 'game', self.target, '采集机-02', lambda **data: None)
        again = export(self.root, 'game', self.target, '采集机-02', lambda **data: None)
        self.assertNotEqual(result['path'], again['path'])
        with zipfile.ZipFile(result['path']) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(set(archive.namelist()), {'game/', 'game/.批次', 'game/fp/', 'game/fp/空目录/', 'game/fp/记录.bin'})
            self.assertEqual(archive.read('game/fp/记录.bin'), self.file.read_bytes())
            self.assertEqual(archive.read('game/.批次').decode(), '已保存')

    def test_partial_export_is_not_published(self):
        def change_source(state, **data):
            if state == 'checking':
                self.file.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, '原件发生变化'):
            export(self.root, 'game', self.target, '采集机', change_source)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_destination_must_be_outside_source(self):
        with self.assertRaisesRegex(ValueError, '原件目录以外'):
            export(self.root, 'game', self.file.parent, '采集机')
