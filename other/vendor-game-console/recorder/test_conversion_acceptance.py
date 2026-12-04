"""验证本地可玩、玩法覆盖与原站已结算回执不会互相替代。"""
import sqlite3
import sys
import tempfile
import unittest
import json
import hashlib
import base64
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'converter'))
sys.path.insert(0,str(ROOT/'converter/lib'))
from acceptance import acceptance_levels,wallet_check,describe_partial
from offline_samples import GameResponseError,_envelope
from run import menu_capture_gap
import shared_shell


class AcceptanceTests(unittest.TestCase):
    def test_archived_common_rule_text_requires_matching_origin_version_and_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            config = project/'other/vendor-game-console/instance/gtt-publish.json'
            config.parent.mkdir(parents=True)
            config.write_text('{"environments":[]}', encoding='utf-8')
            frontend = project/'games/sdstest.ink/wild-ape/frontend'
            index = frontend/'fixtures/resource-index.json'
            index.parent.mkdir(parents=True)
            origin = 'https://test.invalid'
            prefix = 'shared/2c6e37b73c/'
            names = sorted(shared_shell.COMMON_RULE_ASSETS)
            resources = []
            for name in [prefix+'index.js', *names, prefix+'0000000000.12345.json']:
                data = name.encode()
                if name.endswith('.png'):
                    # 1×1 的 Adam7 PNG，作为共享图标的独立测试样本。
                    data = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAAHncGNIAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC')
                file = frontend/name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(data)
                digest = hashlib.sha256(data).hexdigest()
                resources.append(dict(path=name, source=origin+'/'+name, sha256=digest,
                                      source_sha256=digest, size=len(data), source_size=len(data)))
            index.write_text(json.dumps(dict(resources=resources)), encoding='utf-8')
            asset = dict(path='/'+resources[0]['path'], origin=origin, source_sha256=resources[0]['sha256'])
            staging = project/'out'
            def collect(items):
                return shared_shell.same_version_assets(staging, items, config)
            with patch.object(shared_shell, 'COMMON_RULE_INDEX_SHA', hashlib.sha256(index.read_bytes()).hexdigest()):
                self.assertEqual({row['path'] for row in collect([asset])}, {'/'+name for name in names})
                self.assertEqual(collect([dict(asset,origin='https://other.invalid')]), [])
                self.assertEqual(collect([dict(asset,source_sha256='0'*64)]), [])
                existing = dict(asset,path='/'+names[0],source_sha256=resources[1]['sha256'])
                self.assertEqual({row['path'] for row in collect([asset,existing])}, {'/'+n for n in names[1:]})
                corrupt = frontend/names[0]
                corrupt.write_bytes(b'x'*corrupt.stat().st_size)
                with self.assertRaisesRegex(ValueError,'摘要不符'):
                    collect([asset])
            self.assertEqual(collect([asset]), [])

    def test_shared_menu_failure_is_reported_once_at_the_action_actually_taken(self):
        resource='/shared/example/icon.png HTTP 404'
        panels={key:{'actions':['menu'],'missing':[resource]} for key in ('rules','paytable')}
        detail=menu_capture_gap(panels)
        self.assertEqual(detail.count(resource),1)
        self.assertIn('打开操作菜单时',detail)
        self.assertNotIn('滚动',detail)
        panels['paytable']['actions'].append('paytable')
        detail=menu_capture_gap(panels)
        self.assertEqual(detail.count(resource),1)
        self.assertIn('赔付表',detail)
        self.assertIn('滚动',detail)
        self.assertEqual(menu_capture_gap({'rules':{'status':'unverified','actions':[]}}),'')

    def test_rule_boards_and_natural_observation_remain_distinct(self):
        source={'unique_steps':1,'rounds':[dict(number=1,closed=True)]}
        audit=dict(source_rounds=source,verified_steps=1,typescript={'passed':True},
                   rule_sources=[dict(rules=True,sha256='a'*64)],
                   feature_inventory=dict(declared=['普通局'],examples={'普通局':[1]},rules_sha256=['a'*64]),
                   rule_derivation=dict(cases=[dict(name='满屏')],status='verified',natural_rounds={'满屏':0}))
        passed=dict(status='passed')
        observed=acceptance_levels(audit,passed,passed)
        self.assertEqual((observed['rule_boards'],observed['rule_observed'],observed['full_verification']),
                         ('passed','pending','pending'))
        audit['rule_derivation']['natural_rounds']['满屏']=1
        self.assertEqual(acceptance_levels(audit,passed,passed)['rule_observed'],'passed')

    def test_partial_allows_only_whole_matching_rounds_and_reports_first_difference(self):
        def raw(row,st,nst,stake,award):
            return dict(input_row=row,state=st,next=nst,stake=stake,payout=award,wallet_matches=True,board_sha256='a'*64)
        first,second,third=raw(11,1,4,1,0),raw(13,4,1,0,3),raw(17,1,1,1,0)
        rounds=[dict(number=1,closed=True,steps=[first,second]),dict(number=2,closed=True,steps=[third])]
        checked=[dict(step=i,state=s['state'],next=s['next'],stake=s['stake'],captured_win=s['payout'],
                      calculated_win=s['payout'],board_sha256=s['board_sha256'],capture_wallet_matches=True,
                      differences=[]) for i,s in enumerate([first,second,third],1)]
        audit=dict(partial_rule='本款盘面',source_rounds={'rounds':rounds},steps=checked)
        self.assertEqual([r['round'] for r in describe_partial(audit)['rounds']],[1,2])
        checked[1]['capture_wallet_matches']=False
        self.assertEqual([r['round'] for r in describe_partial(audit)['rounds']],[2])
        checked[2].update(calculated_win=2,differences=['tw'])
        self.assertIsNone(describe_partial(audit))
        self.assertEqual(audit['first_difference'],dict(round=2,step=3,input_row=17,fields=['tw'],captured=0,calculated=2))

    def test_receipts_belong_to_one_profile_for_the_exact_game_and_window(self):
        rows=[{'_pg_dt':{'si':dict(sid='8',psid='8',tb=1,tw=2,bl=101)}}]
        audit={'source_rounds':{'rounds':[{'steps':[{'input_row':1,'wallet_matches':True}]}]}}
        with tempfile.TemporaryDirectory() as tmp:
            paths=[Path(tmp)/mode/'tes-test-wallet.sqlite' for mode in ('wallet','wallet-demo')]
            for path,game in zip(paths,('4','3')):
                path.parent.mkdir()
                db=sqlite3.connect(path)
                try:
                    db.executescript((ROOT/'callbacks-0001-wallet.sql').read_text('utf8'))
                    db.execute("INSERT INTO wallets VALUES ('w',?,'p','salt','hash',0,0,NULL)",(game,))
                    db.execute("INSERT INTO receipts VALUES ('8','8',?,'p',10000,20000,1010000,0)",(game,))
                    db.commit()
                finally:
                    db.close()
            actual=wallet_check(rows,audit,'w','3',paths)
            self.assertEqual((actual['status'],actual['source_profile'],actual['matched']),('passed','demo',1))
            zero=[{'_pg_dt':{'si':dict(sid='9',psid='8',tb=0,tw=0,bl=101)}}]
            absent_zero=wallet_check(zero,audit,'w','3',paths)
            self.assertEqual((absent_zero['status'],absent_zero['missing'],absent_zero['missing_zero_amount_steps']),
                             ('pending',1,1))
            explicit=wallet_check(rows,audit,'w','3',paths[0])
            self.assertEqual((explicit['status'],explicit['matched']),('pending',0))
            db=sqlite3.connect(paths[0])
            try:
                db.execute("UPDATE wallets SET game_id='3' WHERE window_id='w'")
                db.commit()
            finally:
                db.close()
            ambiguous=wallet_check(rows,audit,'w','3',paths)
            self.assertEqual((ambiguous['status'],ambiguous['matched']),('pending',0))
            self.assertIn('多个商户',ambiguous['reason'])

    def test_business_refusals_with_or_without_a_previous_board_are_not_new_rounds(self):
        replies=[{'success':False,'result':None,'code':500},
                 {'dt':{'si':{'sid':'previous'}},'err':{'cd':1034}}]
        for reply in replies:
            with self.subTest(reply=reply),self.assertRaises(GameResponseError) as failure:
                _envelope({'status':200,'has_body':True,'mime':'application/json','read':lambda:json.dumps(reply).encode()})
            self.assertEqual(failure.exception.reply,reply)

    def test_same_window_receipts_and_rule_scope(self):
        source={'unique_steps':1,'rounds':[{'number':1,'closed':True,'steps':[{'input_row':1,'wallet_matches':True}]}]}
        audit={'source_rounds':source,'verified_steps':1,'typescript':{'passed':True},'rule_sources':[{'rules':True,'sha256':'a'*64}]}
        rows=[{'_pg_dt':{'si':dict(sid='8',psid='8',tb=1,tw=2,bl=101)}}]
        browser={'status':'passed'}
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'wallet.sqlite'
            with sqlite3.connect(path) as write:
                write.executescript((ROOT/'callbacks-0001-wallet.sql').read_text('utf8'))
                write.execute("INSERT INTO wallets VALUES ('w','3','p','salt','hash',0,0,NULL)")
                write.execute("INSERT INTO receipts VALUES ('8','8','3','p',10000,20000,1010000,0)")
                write.commit()
                absent=wallet_check(rows,audit,'other','3',path)
                self.assertEqual((absent['status'],absent['missing']),('pending',1))
                wallet=wallet_check(rows,audit,'w','3',path)
                self.assertEqual((wallet['status'],wallet['matched']),('passed',1))
                partial=acceptance_levels(audit,wallet,browser)
                self.assertEqual((partial['local_playable'],partial['full_verification']),('passed','pending'))
                audit['feature_inventory']={'declared':['普通局'],'rules_sha256':['a'*64],'examples':{'普通局':[1]}}
                self.assertEqual(acceptance_levels(audit,wallet,browser)['full_verification'],'passed')
                self.assertEqual(acceptance_levels(audit,wallet,{'status':'pending'})['full_verification'],'pending')
                write.execute("UPDATE receipts SET win_units=10000")
                write.commit()
                diff=wallet_check(rows,audit,'w','3',path)
                self.assertEqual(diff['receipt_differences'],[1])
                self.assertEqual(acceptance_levels(audit,diff,browser)['full_verification'],'failed')
                self.assertEqual(acceptance_levels(audit,diff,browser)['local_playable'],'passed')
            write.close()
