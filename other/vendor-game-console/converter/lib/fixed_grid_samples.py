"""同版固定线证据按导航核对。钱包及未完奖励始终保留在各自窗口。"""
from collections import Counter
from decimal import Decimal
import hashlib
import json

from offline_samples import _envelope, _origin, GameResponseError
from pg_player_selection import capture_path
from ways_engine import CaptureGap, RuleGap


def collect(groups, bundle, report, wallet_reader=None, *, actions=None):
    info = next(iter(bundle['game_info'].values()))
    prefix = '/game-api/' + bundle['bootstrap_game'] + '/' + bundle['bootstrap_version'] + '/'
    seen = {}
    samples = []
    batches = report['batches'] = []
    open_rewards = []
    closed_rewards = []
    windows = {}
    report['mini_paid_steps']=0
    totals = dict(expected=0, matched=0, missing=0, raw_differences=[], receipt_differences=[])
    historical=set()
    current_windows={g.get('window') for g in groups if not g.get('supplemental') and g.get('window')}
    for group in sorted(groups,key=lambda g:bool(g.get('supplemental'))):
        number = group['number']
        extra=bool(group.get('supplemental'))
        summary = dict(batch=number, spins=0, paid=0, duplicate=0, actions=0, supplemental=extra)
        batches.append(summary)
        if group.get('excluded'):
            summary['excluded'] = group['excluded']
            continue
        if extra:
            if group.get('window') in current_windows:
                summary['excluded']='同一窗口已有原票记录，避免训练与验收重复'
                continue
            historical.add(number)
        if 'read_rows' in group:
            group['rows']=list(group.pop('read_rows')())
        summary['opening_row']=group.get('opening_row')
        windows[number]=group.get('window') or number
        packets = []
        for index,row in enumerate(group['rows'],1):
            host,path = _origin(row['url'])
            path = capture_path(path)
            if (host!=bundle['bootstrap_origin'] or not path.startswith(prefix)
                    or row['method']!='POST' or row['status']!=200):
                continue
            route = path[len(prefix):].lower()
            if route not in ('gameinfo/get','spin','gesture/select','spin/bonus'):
                continue
            if not row.get('has_body',True):
                raise CaptureGap(f'批次 {number} 的 {route} 没有保存完整正文，请补抓该次入场及回合。')
            try:
                packets.append((index,route,_envelope(row)))
            except GameResponseError:
                summary['rejected'] = summary.get('rejected',0)+1
            except (OSError,ValueError) as exc:
                if isinstance(exc,OSError):
                    raise CaptureGap(f'批次 {number} 的 {route} 原件缺失或不可读，请恢复原件或补抓。') from exc
                raise RuleGap(f'批次 {number} 的 {route} 正文无法解析，请核对归档摘要和回包格式。') from exc
        if not any(route=='spin' for _,route,_ in packets):
            summary['excluded']='本次入场没有有效 Spin'
            continue
        infos=[data for _,route,data in packets if route=='gameinfo/get']
        if not infos or any(data.get(k)!=info.get(k) for data in infos for k in ('mxl','wt','cs','ml')):
            summary['excluded']='缺少同窗初始化或投注、奖级配置不同'
            continue
        pending = {}
        records = []
        for index,route,data in packets:
            if route=='gameinfo/get':
                continue
            si=data['si']
            sid,parent=si.get('sid'),si.get('psid')
            if not sid or not parent:
                raise RuleGap('同版回包缺少可关联的步骤或父局编号，需适配回合识别。')
            fingerprint=hashlib.sha256(json.dumps(si,sort_keys=True).encode()).digest()
            if sid in seen:
                if seen[sid]!=fingerprint:
                    raise RuleGap(f'批次 {number} 出现同一步骤的冲突回包，须核对来源。')
                summary['duplicate']+=1
                continue
            seen[sid]=fingerprint
            report['mini_paid_steps']+=int(((si.get('sf') or {}).get('qa') or 0)>0)
            if route!='spin' or si['st']!=1:
                summary['actions']+=1
                if actions is not None:
                    actions.setdefault((number,parent),[]).append((index,route,group['rows'][index-1].get('action_gs'),si))
                chain=pending.get(parent)
                if chain and chain['next']==si['st']:
                    chain['actions']+=1
                    chain['next']=si['nst']
                    if si['nst']==1:
                        closed_rewards.append(pending.pop(parent))
                else:
                    summary['unlinked_actions']=summary.get('unlinked_actions',0)+1
                continue
            if sid!=parent or si['tb']<=0:
                raise RuleGap(f'批次 {number} 付费首步编号或扣注不符合单次固定线规则。')
            if si['nst']!=1:
                pending[parent]=dict(batch=number,trigger=si['nst'],next=si['nst'],actions=0,
                                     side=(si.get('bf') or {}).get('ws'))
            before,charged,after,stake,win=(Decimal(str(si[k])) for k in ('blb','blab','bl','tb','tw'))
            ok=before-stake==charged and charged+win==after
            records.append(dict(input_row=index,wallet_matches=ok))
            # 原包只在内存中用于提取证据，原始局号、身份和余额不交付。
            samples.append((group['primary'],number,index,si,ok))
            summary['spins']+=1
            summary['paid']+=int(win>0)
        open_rewards.extend(pending.values())
        if records and wallet_reader:
            wallet=wallet_reader(group,records)
            summary['wallet']=wallet
            for key in ('expected','matched','missing'):
                totals[key]+=wallet[key]
            for key in ('raw_differences','receipt_differences'):
                totals[key].extend([dict(batch=number,row=i) for i in wallet[key]])
    batches.sort(key=lambda b:b['batch'])
    report['supplemental_steps']=sum(b['spins'] for b in batches if b['supplemental'])
    report['open_rewards']=open_rewards
    report['closed_rewards']=closed_rewards
    report['paid_starts']=len(samples)
    report['paid_steps']=sum(i[3]['tw']>0 for i in samples)
    if wallet_reader:
        totals['status']=('failed' if totals['raw_differences'] or totals['receipt_differences'] else
                          'passed' if totals['expected'] and totals['expected']==totals['matched'] else 'pending')
        report['source_wallet']=totals
    if len(samples)<2:
        raise CaptureGap('同版可核对的付费盘面不足两局，请保存含中奖及零奖的完整回合。')
    # 优先整批留出。没有可分开的批次时，只按完整的付费起点切分。
    counts=Counter(windows[n] for _,n,_,_,_ in samples)
    paid=Counter(windows[n] for _,n,_,si,_ in samples if si['tw']>0)
    if sum(paid.values())<2 or len(samples)==sum(paid.values()):
        raise CaptureGap('合并同版批次后，建模和独立验算各需至少一条中奖，验算还需一条零奖。请补抓缺少的样本。')
    allowed={windows[n] for _,n,_,_,_ in samples if n not in historical}
    candidates=[n for n in counts if n in allowed and 0<paid[n]<counts[n] and sum(paid.values())>paid[n]]
    if candidates:
        primary=next((windows[n] for main,n,*_ in samples if main),None)
        holdout=primary if primary in candidates else max(candidates,key=counts.get)
        samples.sort(key=lambda x:windows[x[1]]==holdout)
        split=len(samples)-counts[holdout]
        report['holdout_method']='独立窗口'
    else:
        # 只有一个窗口出现中奖时，先尝试按时间切开。零奖全在开头时，按中奖与零奖分层留出。
        samples.sort(key=lambda x:x[1] not in historical)
        first=report['supplemental_steps']
        current=samples[first:]
        if not any(s[3]['tw']>0 for s in current) or not any(not s[3]['tw'] for s in current):
            raise CaptureGap('历史批次可以建模。当前工作单仍缺独立验收用的中奖或零奖回合，请补齐当前任务。')
        split=first+len(current)//2
        winners=[i for i,s in enumerate(samples) if s[3]['tw']>0]
        split=max(first,winners[0]+1,min(split,winners[-1]))
        if all(s[3]['tw']>0 for s in samples[split:]):
            zero=next(i for i,s in enumerate(samples) if i>=first and not s[3]['tw'])
            samples.append(samples.pop(zero))
            split-=1
        report['holdout_method']='逐局留出，同窗可能同时用于建模和核对'
    held=sorted({s[1] for s in samples[split:]})
    report['holdout_batches']=held
    report['holdout_batch']=held[0] if candidates and len(held)==1 else None
    return samples,split
