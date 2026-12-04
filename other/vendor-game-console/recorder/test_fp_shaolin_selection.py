"""从少林足球两份原归档复查选人、免费局和失败分支。运行期间不访问游戏。"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from fp_protocol_evidence import ProtocolEvidence
from fp_game_paths import named_archive
from pg_player_selection import SELECTION, SPIN


ROOT = Path(__file__).resolve().parents[1]
GAME = named_archive(ROOT/'game/fp','PG-少林足球')
FOUR = 'da30560bd79b4b21a7f50fe84f0883d9'
TWELVE = 'f59e97be5e7a4579bdf0e22e57b68a9b'


@unittest.skipUnless((GAME/'manifest.json').exists(), '本机未保存少林足球原包')
class ShaolinSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest = json.loads((GAME/'manifest.json').read_bytes())
        cls.sessions = manifest['fp_archive']['sessions']
        cls.archive = {}
        for row in manifest['rows']:
            batch = row.get('fp_batch_id')
            if batch not in (FOUR,TWELVE) or not row.get('body') or row['fp_row_id']>302:
                continue
            raw = (GAME/row['body']).read_bytes()
            if hashlib.sha256(raw).hexdigest() != row['sha256']:
                raise ValueError(f"少林足球原件校验不符，第 {row['fp_row_id']} 条")
            form = any(h['name'].lower()=='content-type' and 'application/x-www-form-urlencoded' in h['value']
                       for h in row['request_headers'])
            cls.archive.setdefault(batch,{})[row['fp_row_id']] = (row,raw,form)

    def replay(self,batch,watch,*,drop=(),duplicate=(),addresses=None,change=None):
        session = self.sessions[batch]
        evidence = ProtocolEvidence(GAME,session['target_game'],session['fp_window_id'],batch,ROOT/'game')
        results = {}
        with tempfile.TemporaryDirectory() as tmp:
            for original,(row,raw,form) in sorted(self.archive[batch].items()):
                if original>max(watch):
                    break
                if original in drop:
                    continue
                # 为重复响应保留独立的测试记录 ID，避免覆盖其他原件。
                row = dict(row,id=2*original)
                if addresses and original in addresses:
                    row['url'] = addresses[original]
                if change and original in change:
                    evidence.analyze(*evidence.inputs(),published_check=False)
                    codec = evidence.profile[3]
                    data = codec.response(raw,False)
                    change[original](data['si'])
                    raw = codec.reply(data,False,0)
                    path = Path(tmp)/str(original)
                    path.write_bytes(raw)
                    row.update(body=str(path),size=len(raw))
                evidence.navigate(row)
                evidence.response(row,raw,form)
                if original in duplicate:
                    repeated = dict(row,id=row['id']+1)
                    evidence.navigate(repeated)
                    evidence.response(repeated,raw,form)
                if original in watch:
                    results[original] = evidence.analyze(*evidence.inputs(),published_check=False)
        return results

    def test_original_complete_chains_and_errors(self):
        for batch,error,paid,selected,first,last in [
            (FOUR,197,239,240,247,250),(TWELVE,242,283,284,291,302)
        ]:
            with self.subTest(batch=batch):
                self.assertEqual(urlsplit(self.archive[batch][selected][0]['url']).path,SELECTION)
                self.assertEqual(str(json.loads(self.archive[batch][error][1])['err']['cd']),'1034')
                sequence = [paid,selected,*range(first,last+1)]
                reports = self.replay(batch,[error-1,error,*sequence])
                for key in ('paid_rounds','observed_steps','last_spin_row','last_response_sha256'):
                    self.assertEqual(reports[error][key],reports[error-1][key],key)
                baseline = reports[paid]
                for i,number in enumerate(sequence):
                    rep = reports[number]
                    self.assertFalse(rep['blocked'])
                    self.assertEqual(rep['observed_steps'],baseline['observed_steps']+i)
                    self.assertEqual(rep['paid_rounds'],baseline['paid_rounds']+int(number==last))
                    self.assertEqual(rep['round_open'],number!=last)
                    self.assertEqual(rep['last_response_sha256'],self.archive[batch][number][0]['sha256'])
                self.assertTrue(reports[last]['checks']['wallet'])

    def test_duplicate_selection_and_free_step(self):
        original = self.replay(FOUR,[250])[250]
        repeated = self.replay(FOUR,[250],duplicate=(240,247))[250]
        for key in ('observed_steps','paid_rounds','checks','round_open','blocked','last_response_sha256'):
            self.assertEqual(original[key],repeated[key],key)

    def test_invalid_chains_do_not_produce_a_completed_paid_round(self):
        src = urlsplit(self.archive[FOUR][240][0]['url'])
        for name,options in [
            ('缺选人',dict(drop=(240,))),
            ('少一个零投注免费步',dict(drop=(248,))),
            ('来源不同',dict(addresses={240:src._replace(netloc='different.invalid').geturl()})),
            ('游戏不同',dict(addresses={240:src._replace(path=SELECTION.replace('shaolin-soccer','different')).geturl()})),
            ('版本不同',dict(addresses={240:src._replace(path=SELECTION.replace('/v4/','/v3/')).geturl()})),
            ('把选人冒充普通旋转',dict(addresses={240:src._replace(path=SPIN).geturl()})),
            ('改选人父局',dict(change={240:lambda si:si.update(psid='12345')})),
            ('改选人钱包',dict(change={240:lambda si:si.update(blb=42,blab=42,bl=42)})),
            ('在选人扣注',dict(change={240:lambda si:si.update(tb=1,tbb=1)})),
            ('跳过免费次数',dict(change={248:lambda si:si['fs'].update(s=1)})),
            ('改免费累计奖金',dict(change={248:lambda si:si['fs'].update(aw=23)})),
        ]:
            with self.subTest(case=name):
                reports=self.replay(FOUR,[239,250],**options)
                self.assertTrue(reports[250]['blocked'])
                self.assertFalse(reports[250]['checks']['wallet'])
                self.assertEqual(reports[250]['paid_rounds'],reports[239]['paid_rounds'])


if __name__=='__main__':
    unittest.main()
