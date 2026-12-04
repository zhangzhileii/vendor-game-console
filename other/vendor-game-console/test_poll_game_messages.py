"""在临时工作单验证跨批问题、原票边界和轮询顺序。"""
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import urllib.parse

spec = importlib.util.spec_from_file_location('poll_game_messages', Path(__file__).with_name('poll-game-messages.py'))
poller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(poller)


class PollTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        db = sqlite3.connect(self.state / 'worklist.sqlite')
        try:
            db.executescript("""
                CREATE TABLE queue_items(batch_id TEXT,game_id TEXT,family TEXT,phase TEXT);
                CREATE TABLE queue_slots(batch_id TEXT,window_id TEXT,source_id TEXT,returned_to TEXT);
                INSERT INTO queue_items VALUES ('a1','a',NULL,'current'),('a2','a',NULL,'current'),
                    ('a3','a',NULL,'current'),('a-return','a',NULL,'failed'),('a-x','a','a1','removed'),
                    ('b1','b',NULL,'current'),('c1','c',NULL,'failed');
                INSERT INTO queue_slots VALUES ('a1','w1',NULL,NULL),('a-return','wr',NULL,'w1');
            """)
            db.commit()
        finally:
            db.close()
        items = [('a','a1'),('a','a2'),('b','b1'),('c','c1')]
        (self.state / '自动开窗批次.json').write_text(json.dumps({'名单':'roster.json'}),encoding='utf8')
        (self.state / 'roster.json').write_text(json.dumps({'items':[dict(game_id=g, originalWindowTask=t) for g,t in items]}),encoding='utf8')
        self.waves = [dict(id=1,members=[dict(gameId='a',originalId='a1'),dict(gameId='b',originalId='b1')]),
                      dict(id=2,members=[dict(gameId='a',originalId='a2')])]
        self.calls = []

    def message(self, msg_id, *sources):
        return dict(id=msg_id, status='open',stage='spin',detail='问题',repairHint='核对回执',sources=list(sources))

    def get(self, path):
        if path == '/api/worklist':
            return dict(queue=dict(collectionWaves=self.waves))
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
        game, after = query['gameId'][0], int(query['after'][0])
        self.calls.append((game, after))
        if game == 'a' and not after:
            return dict(messages=[self.message(3,dict(ticketId='a2'))],nextAfter=3)
        if game == 'a':
            return dict(messages=[self.message(5,dict(ticketId='a-return'),dict(conversionFamilyIds=['a2']),
                                               dict(ticketId='a-x'),dict(ticketId='a3'))],nextAfter=None)
        if game == 'b':
            return dict(messages=[self.message(4,dict(ticketId='b1'))],nextAfter=None)
        return dict(messages=[],nextAfter=None)

    def test_polls_once_and_assigns_each_message_by_its_own_sources(self):
        rows = list(poller.poll(self.state,self.get))
        self.assertEqual(self.calls,[('a',0),('a',3),('b',0),('c',0)])
        self.assertEqual([(r['batch'],r.get('messageId')) for r in rows],[(1,5),(1,4),(2,3),(None,None)])
        multi = rows[0]
        self.assertEqual((multi['batches'],multi['matchingSources'],multi['totalSources']),([1,2],2,4))
        self.assertEqual([s['batches'] for s in multi['sources']],[[1],[2]])
        self.assertEqual(multi['source']['ticketId'],'a-return')
        self.assertEqual(rows[-1],dict(batch=None,game='c',outstanding=0))

    def test_before_first_window_reads_only_roster_sources(self):
        self.waves = []
        rows = list(poller.poll(self.state,self.get))
        self.assertEqual([r.get('messageId') for r in rows],[3,5,4,None])
        self.assertTrue(all(r['batch'] is None for r in rows))
        self.assertEqual(rows[1]['matchingSources'],2)

    def test_without_roster_unassigned_sources_are_visible_without_false_batch(self):
        (self.state / '自动开窗批次.json').unlink()
        rows = list(poller.poll(self.state,self.get))
        multi = next(r for r in rows if r.get('messageId')==5)
        self.assertEqual(multi['batches'],[1,2,None])
        self.assertEqual([s['batches'] for s in multi['sources']],[[1],[2],[None],[None]])
        self.assertEqual(len([r for r in rows if r.get('messageId')==5]),1)


if __name__ == '__main__':
    unittest.main()
