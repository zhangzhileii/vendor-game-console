import pathlib,sys,unittest
from types import SimpleNamespace
from unittest.mock import patch,Mock
root=pathlib.Path.cwd()
here=pathlib.Path(__file__).resolve().parent
sys.path[:0]=[str(here),str(root/'recorder'),str(root/'converter/lib')]
import fp_live_revision as live
from fp_protocol_evidence import ProtocolEvidence
from fp_rule_readiness import rule_result

class RevisionWaitTests(unittest.TestCase):
    def setUp(self):
        self.state=live.RecheckWindow();self.now=0
        self.source=SimpleNamespace(identity={'game_id':'tes-114','window_id':'w','batch_id':'b'})
        self.report={**self.source.identity,'entry_row':2,'source_sha256':'a'*64,'observed_steps':155,
            'paid_rounds':47,'last_spin_row':373,'round_open':False,
            'rule_readiness':rule_result('ready','',entry=2)}
    def call(self,revision=1,stamp='b'*64,entry=2):
        return self.state.assess(self.source,stamp,entry,revision,[],self.report,lambda:self.now)
    def test_publish_mismatch_waits_then_exact_source_succeeds(self):
        with patch.object(live,'published',return_value='b'*64),patch.object(live,'recheck',
                side_effect=[live.RevisionChanged('源码不一致'),self.report]) as recheck:
            self.assertEqual(self.call()['rule_readiness']['status'],'checking')
            self.now=4;result=self.call(9)
            self.assertEqual(recheck.call_count,1);self.assertEqual(result['rule_readiness']['action'],'wait')
            self.assertFalse(result['rule_readiness']['current']);self.assertEqual(result['observed_steps'],155)
            self.now=5;self.assertEqual(self.call(10),self.report)
    def test_deadline_preserves_cause_evidence_and_does_not_issue_more(self):
        with patch.object(live,'recheck',side_effect=TimeoutError) as recheck:
            self.call();self.now=140;self.call(44,'c'*64)
            self.assertEqual(recheck.call_args.kwargs['timeout'],10)
            self.now=150;rr=self.call(45,'c'*64)['rule_readiness']
            self.assertEqual((rr['status'],rr['action'],rr['recheck_attempts']),('failed','review',2))
            self.assertIn('工作进程等待超时',rr['reason']);self.assertEqual(rr['source_sha256'],'a'*64)
            self.now=151;self.assertEqual(self.call(90,'c'*64)['rule_readiness']['status'],'failed');self.assertEqual(recheck.call_count,2)
            self.assertEqual(self.call(90,'d'*64)['rule_readiness']['status'],'checking');self.assertEqual(recheck.call_count,3)
    def test_wrong_navigation_body_or_new_publish_never_accepted(self):
        for changed,marker in [({'window_id':'other'},'b'),({'source_sha256':'d'*64},'b'),({'entry_row':0},'b'),({},'c')]:
            self.state=live.RecheckWindow()
            with patch.object(live,'published',return_value=marker*64),patch.object(live,'recheck',return_value={**self.report,**changed}):
                self.assertEqual(self.call()['rule_readiness']['action'],'wait')
    def test_real_model_error_stays_terminal(self):
        model={**self.report,'rule_readiness':rule_result('needs_adapter','当前玩法未覆盖',entry=2)}
        with patch.object(live,'published',return_value='b'*64),patch.object(live,'recheck',return_value=model):
            self.assertEqual(self.call(),model)
    def test_latest_rules_keeps_wait_ahead_of_static_failure(self):
        with patch.object(live,'recheck',side_effect=live.RevisionChanged('源码不一致')):
            transient=self.call()
        src=SimpleNamespace(pending={},unavailable={'file':(1,False,False)},navigation=2)
        self.assertEqual(ProtocolEvidence.latest_rules(src,transient),transient['rule_readiness'])
    def test_late_worker_never_publishes_mixed_hash(self):
        stored=Mock(navigation=2,records={},saved_panels=SimpleNamespace(previous=[]))
        with patch.object(live,'verify_source',side_effect=[None,live.RevisionChanged('源码变化')]) as guard,patch.object(live,'_checker',return_value=stored):
            with self.assertRaises(live.RevisionChanged): live._check((),[],[],2,9,'a'*64)
            self.assertEqual(guard.call_count,2)
    def test_no_business_payloads_or_requests_on_worker_wait(self):
        with patch.object(live,'recheck',side_effect=live.BrokenProcessPool('worker closed')):
            result=self.call()
        self.assertIsNot(result,self.report)
        self.assertEqual(result['paid_rounds'],47);self.assertFalse(result['round_open'])
        self.assertIn('工作进程已退出',result['rule_readiness']['reason'])

    def test_previous_recorder_checks_current_published_version_before_loading_inputs(self):
        with patch.object(live,'published',return_value='old-parent-published'), \
             patch.object(live,'verify_source',side_effect=live.RevisionChanged('测试用摘要不符')) as verify:
            with self.assertRaises(live.RevisionChanged):
                live._check((), [], [], 2, 1)
        verify.assert_called_once_with('old-parent-published')


if __name__=='__main__': unittest.main()
