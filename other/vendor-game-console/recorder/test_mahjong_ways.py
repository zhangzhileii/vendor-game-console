"""麻将胡了一代的协议路由与免费局边界回归。"""
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'converter/lib'))
from compile_engine import captured_steps
from mahjong_ways import calculate
from ways_engine import RuleGap


class MahjongWaysTest(unittest.TestCase):
    @staticmethod
    def sample(scatter_count=0):
        # 每轴只选自己的符号，确保本步没有从第一轴开始的三连。
        board = [symbol for symbol in range(2, 7) for _ in range(6)]
        for col in range(scatter_count):
            board[col * 6 + 1] = 1
        return dict(orl=board, rl=board, cs=.01, ml=10, st=1, nst=1, ssb=None,
                    _parent_link='root', tb=2.0, blb=20, blab=18, bl=18, tw=0)

    def test_four_scatter_and_last_free(self):
        docs = [{}] * 8
        with self.assertRaisesRegex(RuleGap, '结算仍待适配'):
            calculate(None, self.sample(5), docs)
        previous = calculate(None, self.sample(4), docs)
        self.assertEqual(previous['fs'], dict(s=14, ts=14, nosa=14, aw=0))
        free = dict(self.sample(0), _parent_link='same')
        for _ in range(14):
            previous = calculate(previous, free, docs)
        self.assertEqual((previous['nst'], previous['fs']['s'], previous['tb']), (1, 0, 0))

    def test_parent_relation_only_for_exact_game(self):
        for slug, version, expected in (('mahjong-ways', 'v2', True), ('mahjong-ways2', 'v2', False),
                                       ('mahjong-ways', 'v3', False)):
            spin = f'/game-api/{slug}/{version}/Spin'
            origin = 'https://example.invalid'
            rows = []
            for sid, parent in [('1', '1'), ('2', '1'), ('3', 'wrong')]:
                si = self.sample()
                del si['_parent_link']
                si.update(sid=sid, psid=parent)
                rows.append(dict(url=origin+spin, method='POST', status=200, _pg_dt={'si': si}))
            steps = captured_steps(rows, dict(spin_paths=[spin], origin_routes={origin:['POST '+spin]}))
            self.assertTrue(all('sid' not in s and 'psid' not in s for s in steps))
            if expected:
                self.assertEqual([s['_parent_link'] for s in steps], ['root', 'same', 'unlinked'])
                for field in ('sid','psid'):
                    rows[0]['_pg_dt']['si'][field] = ''
                    with self.assertRaisesRegex(RuleGap,'缺少可关联'):
                        captured_steps(rows, dict(spin_paths=[spin], origin_routes={origin:['POST '+spin]}))
                    rows[0]['_pg_dt']['si'][field] = '1'
            else:
                self.assertTrue(all('_parent_link' not in s and '_same_parent' not in s for s in steps))


if __name__ == '__main__':
    unittest.main()
