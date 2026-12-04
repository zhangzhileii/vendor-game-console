"""在单窗未归档的原件上运行转换器规则预检，只公布可复核的摘要。"""
import subprocess
import threading

from capture_round_audit import captured_rounds
from compile_engine import compile_rules, read_rules, symbol_paytable_gap
from emitter import ENGINE_MODULES
from offline_samples import build_samples
from ways_engine import RuleGap


_WORKERS = threading.BoundedSemaphore(2)


DEFAULT_ACTION = {'checking':'wait', 'needs_adapter':'needs_adapter', 'failed':'review', 'ready':'ready'}


def rule_result(status, reason, *, entry, source=None, spin=None):
    return dict(status=status, action=DEFAULT_ACTION.get(status,'collect_samples'), current=status!='checking', reason=reason, gaps=[reason] if reason else [],
                family=None, entry_row=entry, through_spin_row=spin, source_sha256=source,
                checked_steps=0, checked_rounds=0, rule_sources=[])


def set_gaps(result, gaps, status='needs_capture', *, action=None, panels=()):
    result.update(status=status,action=action or DEFAULT_ACTION.get(status,'collect_samples'),
                  panels=list(panels),reason=gaps[0],gaps=list(dict.fromkeys(gaps)))
    return result


def classify_model(result, family, audit, source, protocol):
    # 缺生成引擎仍阻止正式转换。只有本窗完整复算且留出集覆盖输赢，才允许走已有的结清后续采检查。
    result.pop('failure_code', None)
    covered = ((audit.get('holdout_paid_steps') or 0) > 0 and (audit.get('holdout_zero_steps') or 0) > 0
               and audit.get('verified_steps') == source['unique_steps'] == protocol['observed_steps']
               and source['closed_rounds'] == protocol['paid_rounds'])
    if audit.get('scope')=='base_lines':
        reasons=[i['reason'] for i in audit.get('issues',[]) if i.get('kind')=='needs_adapter']
        set_gaps(result,reasons or ['仅已核对普通线奖，特殊状态仍需适配。'],'needs_adapter')
        result['issues']=audit.get('issues',[])
    elif family not in ENGINE_MODULES:
        set_gaps(result, ['本玩法缺少对应的 TypeScript 引擎。'], 'needs_adapter')
        if covered:
            result['failure_code'] = 'verified_payout_missing_generator'
    elif not covered:
        set_gaps(result, ['逐步复算或留出集尚未覆盖本次全部有效回包。'], action='review')
    else:
        result.update(status='ready',action='ready',reason='同次启动的规则原件、适用玩法和留出派彩已核实，可归档转换。',gaps=[])


class LiveRuleCheck:
    def __init__(self,archive_root=None,target=None):
        self.archive_root = archive_root
        self.target = target or {}
        self.development_cache = {}
        self.development_archive = None
        self.static_key = None
        self.materials = None
        self.static_failure = None
        self.last_key = None
        self.last = None
        self.next_check = 0.

    def evaluate(self, folder, manifest, rows, protocol, *, clock, force):
        entry = protocol['entry_row']
        spin = protocol.get('last_spin_row')
        result = rule_result('needs_capture','',entry=entry,source=protocol['source_sha256'],spin=spin)
        if protocol.get('issue_kind')=='needs_adapter':
            return set_gaps(result,[protocol['issue']],'needs_adapter')
        if not manifest or not protocol['checks']['gameInfo']:
            issue=protocol['issue'] or '等待同一次启动的入口脚本、规则原件和初始化回包。'
            if protocol['checks']['startup'] and protocol.get('round_open') is True and protocol.get('open_step_sha256'):
                return set_gaps(result,[issue],action='review' if protocol.get('blocked') else 'wait')
            return set_gaps(result,[issue],action='reload_entry')
        if protocol.get('blocked'):
            return set_gaps(result,[protocol['issue'] or '原包中的回合顺序或内容需要核对。'],action='review')
        key=(entry,tuple((a['origin'],a['path'],a['source_sha256']) for a in manifest['assets']))
        if self.static_key != key:
            self.static_key = key
            self.static_failure = None
            self.materials = None
            try:
                self.materials=read_rules(folder,manifest)
            except (RuleGap,ValueError,TypeError,KeyError,IndexError,RecursionError):
                self.static_failure='本次原版规则或赔付表结构尚不能核对。'
        if self.static_failure:
            return set_gaps(result,[self.static_failure],'needs_adapter')
        tables, _, sources = self.materials
        result['rule_sources'] = sources
        gaps,panels=[],[]
        if not tables and not any(r.get('paytable') for r in sources):
            panels.append('paytable')
            gaps.append(symbol_paytable_gap(sources) if any(r.get('raw_symbol_sections') for r in sources)
                        else '本次启动尚未核实包含符号倍率的原版赔付表文件。')
        if not any(r.get("rules") for r in sources):
            gaps.append('本次启动尚未核实原版玩法说明文件。')
            panels.append('rules')
        if gaps:
            unmapped = not any(r.get('paytable') for r in sources) and any(r.get('raw_symbol_sections') for r in sources)
            if unmapped:
                return set_gaps(result,gaps,'needs_adapter')
            return set_gaps(result,gaps,action='open_panels',panels=panels)
        if protocol['round_open'] is not False or not all(value for key,value in protocol['checks'].items() if key!='wallet'):
            return set_gaps(result,[protocol['issue'] or '继续采集完整付费局、留出有奖和零奖步骤。'])
        requests = [r for r in rows if r['method']=='POST']
        evidence_key = (key,tuple((r['id'],r['sha']) for r in requests))
        if self.last_key == evidence_key:
            return {**self.last,'source_sha256':result['source_sha256']}
        if not force and clock()<self.next_check:
            return rule_result('checking','正在等待核对本次最新规则与回合。',entry=entry,spin=spin)
        started=clock()
        if not _WORKERS.acquire(timeout=5. if force else 0.):
            if not force:
                return rule_result('checking','同窗规则原件已就绪，正在等待复算。',entry=entry,spin=spin)
            return set_gaps(result,['同时核对的窗口较多，本窗未取得最终验算结果。'],'failed')
        try:
            self._compile(folder,manifest,requests,protocol,result)
        except (OSError,subprocess.SubprocessError,ImportError):
            set_gaps(result,['本机规则预检未能执行完毕，请保留原件并查看正式转换报告。'],'failed')
        finally:
            _WORKERS.release()
        self.last_key, self.last = evidence_key, result
        # 成本随样本数提高时延长间隔，输入停止变化后仍会核对最终一局。
        self.next_check=clock()+max(1.5,min(5.,2*(clock()-started)))
        return result

    def _compile(self,folder,manifest,requests,protocol,result):
        # 保留原始二进制形态，由转换器自己的版本识别和适配器解码。
        from fp_settled_entry import live_openings_for
        bundle,samples=build_samples(requests,manifest['entry']['path'],manifest['entry']['origin'],
                                    captured_assets=(folder,manifest),separate_wallet=True,
                                    live_verified_openings=live_openings_for(protocol,requests))
        if not bundle.get('game_info') or not bundle.get('spin_paths') or not samples.get('complete_rounds'):
            binary=samples.get('binary_protocol') or {}
            gaps=list(binary.get('gaps') or samples.get('gaps') or ['未核对到与本次启动关联的完整结算协议。'])
            set_gaps(result,gaps,binary.get('failure_kind') or 'needs_capture')
        else:
            source=captured_rounds(requests,bundle)
            development=None
            if (self.target.get('site'),bundle.get('bootstrap_game'),bundle.get('bootstrap_version'))==('tes-67','shaolin-soccer','v4'):
                from fp_game_paths import directory_for
                from shaolin_soccer import independent_development
                from ways_engine import CaptureGap
                if self.archive_root is None:
                    return set_gaps(result,['当前窗缺少原队列归档来源，等待可核对的同族开发样本。'])
                if self.development_archive is None:
                    self.development_archive=directory_for(self.archive_root,self.target)
                meta={'fp_selection':{'round_session':protocol['batch_id'],'round_start_row':protocol['entry_row'],
                                      'startup_sha256':protocol.get('entry_sha256')}, 'round_window':protocol['window_id']}
                try:
                    development=independent_development(self.development_archive,meta,folder,manifest,requests,bundle,
                                                        cache=self.development_cache)
                except CaptureGap as exc:
                    return set_gaps(result,[str(exc)])
                result['independent_development']=development['source']
            def earlier_hallow(sources):
                from fp_game_paths import directory_for
                from hallow_development import previous
                from ways_engine import CaptureGap
                if self.target.get('site') not in ('tes-35','tes-60','tes-79','tes-1601012','tes-83','tes-53','tes-1402846') or self.archive_root is None:
                    raise CaptureGap('缺少同款原票归档')
                if self.development_archive is None:
                    self.development_archive=directory_for(self.archive_root,self.target)
                meta={'fp_selection':{'round_session':protocol['batch_id'],'startup_sha256':protocol.get('entry_sha256')},
                      'round_window':protocol['window_id']}
                return previous(self.development_archive,meta,folder,manifest,requests,bundle,sources,cache=self.development_cache)

            model,audit=compile_rules(requests,folder,manifest,bundle,native=True,independent=development,earlier_hallow=earlier_hallow,
                                      rule_materials=self.materials,source_rounds=source)
            result['rule_sources']=audit['rule_sources']
            if audit.get('independent_development'):
                result['independent_development']=audit['independent_development']
            if result.get('independent_development'):
                result['current_development_steps']=audit.get('training_steps',0)
                result['blind_holdout_steps']=audit.get('holdout_steps',0)
            result.update(checked_rounds=source['closed_rounds'],checked_steps=source['unique_steps'],
                          family=audit.get('family') or audit.get('matched_family'))
            if not model:
                set_gaps(result,audit.get('preflight_gaps') or audit.get('gaps') or ['当前玩法规则未核实。'],
                         audit.get('failure_kind') or 'needs_adapter')
                if audit.get('failure_code') in ('unmatched_grouped_ways','verified_payout_missing_generator') and result['status'] == 'needs_adapter':
                    result['failure_code'] = audit['failure_code']
            else:
                classify_model(result, model['family'], audit, source, protocol)
