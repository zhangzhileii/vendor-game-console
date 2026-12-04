"""把原版画面、已支持玩法、原站钱包和全玩法覆盖分别取证。"""
from contextlib import closing, ExitStack
from decimal import Decimal
from pathlib import Path
import sqlite3

from offline_samples import _envelope


def describe_partial(audit):
    """把逐步验算和原始请求对齐，定位差异或输出已闭合的本地联调样本。"""
    source=audit.get('source_rounds',{})
    checked=audit.get('steps') or []
    originals=[(r,s) for r in source.get('rounds',[]) for s in r['steps']]
    if not checked or len(checked)!=len(originals):
        return None
    if any(source.get('counts',{}).get(k) for k in ('conflicting_duplicate','out_of_sequence','invalid_round_stake')):
        return None
    fixture=[]
    for index,(calc,(r,raw)) in enumerate(zip(checked,originals),1):
        if (calc.get('step')!=index or calc.get('state')!=raw['state'] or calc.get('next')!=raw['next']
                or calc.get('stake')!=raw['stake'] or calc.get('captured_win')!=raw['payout']):
            return None
        if calc.get('differences'):
            audit['first_difference']=dict(round=r['number'],step=index,input_row=raw['input_row'],
                    fields=calc['differences'],captured=raw['payout'],calculated=calc['calculated_win'])
            if 'win_tier' in calc:
                audit['first_difference']['win_tier']=calc['win_tier']
            return None
        if (not audit.get('partial_rule') or not r['closed'] or calc.get('board_sha256')!=raw.get('board_sha256')
                or not raw.get('board_sha256') or not raw['wallet_matches'] or not calc.get('capture_wallet_matches')
                or calc.get('calculated_win')!=raw['payout']):
            continue
        if not fixture or fixture[-1]['round']!=r['number']:
            fixture.append(dict(round=r['number'],expected=len(r['steps']),steps=[]))
        fixture[-1]['steps'].append(dict(row=raw['input_row'],board_sha256=raw['board_sha256'],
                                         stake=raw['stake'],award=calc['calculated_win']))
    rounds=[dict(round=r['round'],steps=r['steps']) for r in fixture if len(r['steps'])==r['expected']]
    if not rounds:
        return None
    return dict(mode='verified-captured-rounds',rule=audit['partial_rule'],rounds=rounds,
                usage='在 vendor-game-console 运行 node converter/local-settlement.ts <本报告路径> <回合编号> <模拟期初余额>。金额按原下注，输出仅用于本地联调。')


def wallet_check(rows, audit, window, game, database):
    steps=[s for r in audit['source_rounds']['rounds'] for s in r['steps']]
    bad=[s['input_row'] for s in steps if not s['wallet_matches']]
    result=dict(status='pending',expected=len(steps),matched=0,missing=0,raw_differences=bad,receipt_differences=[])
    if bad or audit.get('wallet_discrepancies'):
        result['status']='failed'
    if not window or not database:
        result['missing']=len(steps)
        result['reason']='缺少这次入场对应的原站钱包回执。'
        return result
    try:
        paths=(database,) if isinstance(database,Path) else database
        with ExitStack() as stack:
            owner=None
            for path in paths:
                if not path.is_file():
                    continue
                db=stack.enter_context(closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)))
                if not db.execute('SELECT 1 FROM wallets WHERE window_id=? AND game_id=?',(window,game)).fetchone():
                    continue
                if owner is not None:
                    result.update(missing=len(steps),reason='多个商户钱包登记了同一游戏窗口，尚不能唯一归属其回执。')
                    return result
                owner=db
                profile={'wallet':'normal','wallet-demo':'demo'}.get(path.parent.name,'explicit')
                if path.parent.name.startswith('wallet-sds_fp_'):
                    profile=path.parent.name.removeprefix('wallet-')
            if owner is None:
                result.update(missing=len(steps),reason='已查钱包中没有对应的原窗与游戏。')
                return result
            receipts=dict((sid,(parent,bet,win,balance)) for sid,parent,bet,win,balance in owner.execute(
                'SELECT r.bet_id,r.parent_bet_id,r.bet_units,r.win_units,r.balance_after '
                'FROM receipts r JOIN wallets w ON w.player_name=r.player_name AND w.game_id=r.game_id '
                'WHERE w.window_id=? AND w.game_id=?',(window,game)))
            result['source_profile']=profile
    except sqlite3.Error:
        result['reason']='暂时无法读取这次入场的钱包回执。'
        return result
    for s in steps:
        si=_envelope(rows[s['input_row']-1])['si']
        actual=receipts.get(str(si['sid']))
        if actual is None:
            result['missing']+=1
            if si['tb']==0 and si['tw']==0:
                result['missing_zero_amount_steps']=result.get('missing_zero_amount_steps',0)+1
            continue
        expected=(str(si['psid']),*(Decimal(str(si[k]))*10000 for k in ('tb','tw','bl')))
        if actual!=expected:
            result['receipt_differences'].append(s['input_row'])
        else:
            result['matched']+=1
    if result['receipt_differences']:
        result['status']='failed'
    elif result['status']!='failed' and steps and result['matched']==len(steps):
        result['status']='passed'
    return result


def acceptance_levels(audit, wallet, browser):
    source=audit['source_rounds']
    expected = len(audit['steps']) if audit.get('scope')=='base_lines' else source['unique_steps']
    verified=expected>0 and audit.get('verified_steps')==expected and audit['typescript'].get('passed') is True
    local='passed' if verified and browser.get('status')=='passed' else 'pending'
    # 只有适配器从本版原文逐项列出的玩法清单，才能界定「全部」；已见状态不能充当穷举。
    inventory=audit.get('feature_inventory') or {}
    refs={r['sha256'] for r in audit.get('rule_sources',[]) if r.get('rules') and r.get('sha256')}
    examples=inventory.get('examples') or {}
    closed={r['number'] for r in source['rounds'] if r['closed']}
    declared=inventory.get('declared') or []
    complete=bool(refs and set(inventory.get('rules_sha256') or [])==refs and declared and
                  set(declared)==set(examples) and all(v and all(n in closed for n in v) for v in examples.values()))
    full='failed' if wallet['status']=='failed' else 'passed' if local=='passed' and complete and wallet['status']=='passed' else 'pending'
    checks=dict(local_playable=local,full_verification=full,source_wallet=wallet['status'],
                all_features='passed' if complete else 'pending')
    derived=audit.get('rule_derivation') or {}
    if derived.get('cases'):
        checks['rule_boards']='passed' if derived.get('status')=='verified' and verified else 'pending'
        observed=derived.get('natural_rounds') or {}
        checks['rule_observed']='passed' if observed and all(type(n) is int and n>0 for n in observed.values()) else 'pending'
        if checks['rule_boards']!='passed' or checks['rule_observed']!='passed':
            if checks['full_verification']=='passed':
                checks['full_verification']='pending'
            checks['all_features']='pending'
    return checks
