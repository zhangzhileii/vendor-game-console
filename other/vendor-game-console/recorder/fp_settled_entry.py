"""按本窗已写盘的完整付费回合核实暖入场，只供录制器识别当前 GameInfo。"""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from captured_client import _key
from offline_samples import GAME, VERIFY, GameResponseError, live_info_stamp, _envelope
from pg_settled_round import check_round as check_stored_round, warm_free_counts


def window_ledger(root, identity):
    """按原窗唯一归属选账本，禁止从其他商户借用回执。"""
    import sqlite3
    from contextlib import closing
    import re
    base = root / 'instance'
    found = []
    for folder in [base/'wallet', base/'wallet-demo', *base.glob('wallet-sds_fp_*')]:
        if folder.name.startswith('wallet-sds_fp_') and not re.fullmatch(
                r'wallet-sds_fp_(normal_(0[1-9]|10)|demo_0[1-5])', folder.name):
            continue
        path = folder / 'tes-test-wallet.sqlite'
        if not path.is_file():
            continue
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
            if db.execute('SELECT 1 FROM wallets WHERE window_id=? AND game_id=?',
                          (identity['window_id'],identity['game_id'][4:])).fetchone():
                found.append(path)
    if len(found) != 1:
        raise ValueError('未找到唯一的原窗钱包')
    return found[0]


def _journal_rows(folder, identity, before):
    rows = {}
    if folder.name != identity['batch_id']:
        archive = json.loads((folder / 'manifest.json').read_bytes())
        session = archive['fp_archive']['sessions'][identity['batch_id']]
        if archive['target_game']['site'] != identity['game_id'] or session['fp_window_id'] != identity['window_id']:
            return []
        return sorted((dict(r,id=r['fp_row_id']) for r in archive['rows']
                       if r.get('fp_batch_id')==identity['batch_id'] and r.get('fp_window_id',identity['window_id'])==identity['window_id']
                       and r['fp_row_id']<before), key=lambda r:r['id'])
    with (folder / 'requests.journal').open('rb') as stream:
        # 录制器持有首字节锁。只读已经完整写入的索引行。
        stream.seek(1)
        header = json.loads(b'{' + stream.readline())
        if (folder.name != identity['batch_id'] or header.get('id') != identity['batch_id']
                or header.get('fp_window_id') != identity['window_id']
                or header.get('target_game', {}).get('site') != identity['game_id']):
            return []
        for line in stream:
            if not line.endswith(b'\n'):
                break
            row = json.loads(line)
            if row['id'] >= before:
                continue
            path = urlsplit(row['url']).path
            if (row['type'] == 'document' or GAME.fullmatch(path) or path in VERIFY or '/assets/main/index' in path
                    or (identity.get('game_id')=='tes-84' and path=='/game-api/queen-of-bounty/v2/Spin/Bonus')):
                rows[row['id']] = row
    return [rows[k] for k in sorted(rows)]


def _body(folder, row):
    path = Path(row['body'])
    if (row['state'] != 'complete' or row['status'] != 200 or path.parent != Path('bodies')
            or not 0 < row['size'] <= 12 << 20):
        raise ValueError('原件缺失')
    data = (folder / path).read_bytes()
    if len(data) != row['size'] or row.get('sha256') and hashlib.sha256(data).hexdigest()!=row['sha256']:
        raise ValueError('正文尺寸有变')
    return data


def queen_pending_choice(folder, identity, entry, route, info, opening):
    """只追踪已选定的同一免费局，不能据此确认付费次数或结清。"""
    import sqlite3
    from contextlib import closing
    from decimal import Decimal
    from pg_settled_round import _config, queen_choice_entry
    p=Path(folder).resolve()
    if (identity.get('game_id')!='tes-84' or route[1:]!=('queen-of-bounty','v2')
            or p.name!=identity['batch_id'] or p.parent.parts[-3:]!=('game','fp','.fp-pending')):
        return False
    try:
        rows=_journal_rows(p,identity,entry['id'])
        prefix='/game-api/queen-of-bounty/v2/'
        actions=[r for r in rows if r['method']=='POST' and urlsplit(r['url']).path.lower().endswith(('/spin','/spin/bonus'))]
        trigger,pick=actions[-2:]
        nav=trigger['fp_rule_entry_row']
        if (pick.get('fp_rule_entry_row')!=nav or pick.get('state') not in ('pending','failed')
                or pick.get('body') or pick.get('size') or _key(pick['url'])!=(route[0],prefix+'Spin/Bonus')
                or _key(trigger['url']) not in [(route[0],prefix+x) for x in ('spin','Spin')]
                or info.get('fp_rule_entry_row')!=entry['id'] or not nav<trigger['id']<pick['id']<entry['id']<info['id']):
            return False
        if any(r.get('fp_window_id',identity['window_id'])!=identity['window_id']
               or r.get('fp_batch_id',identity['batch_id'])!=identity['batch_id'] for r in (trigger,pick,info,entry)):
            return False
        docs=[r for r in rows if r['type']=='document' and r['id']>=nav and _key(r['url'])==_key(entry['url'])]
        if not docs or docs[0]['id']!=nav or any(hashlib.sha256(_body(p,r)).hexdigest()!=entry['sha'] for r in docs):
            return False
        def read(r):
            return _envelope(dict(r,has_body=True,read=lambda:_body(p,r)))
        prior=[r for r in rows if r.get('fp_rule_entry_row')==nav and r['id']<trigger['id']
               and _key(r['url'])==(route[0],prefix+'GameInfo/Get')]
        if not prior or any(_config(read(r),route[1:])!=_config(opening,route[1:]) for r in prior):
            return False
        start=read(trigger)['si']
        selected=opening['ls']['si']
        if opening['bl']!=selected['bl'] or not queen_choice_entry([start,selected],ongoing=True):
            return False
        # 已有后续派彩时只核对触发和选择这两步，不能把之后的回执归到选择上。
        ledger=window_ledger(p.parents[3],identity)
        with closing(sqlite3.connect(ledger.as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
            receipts=db.execute("""SELECT bet_id,bet_units,win_units,balance_after FROM receipts
                JOIN wallets USING(game_id,player_name) WHERE window_id=? AND game_id='84'
                AND parent_bet_id=? AND (bet_id IN (?,?) OR bet_units>0)""",
                (identity['window_id'],start['sid'],start['sid'],selected['sid'])).fetchall()
        return receipts==[(str(start['sid']),*(Decimal(str(start[k]))*10000 for k in ('tb','tw','bl')))]
    except (sqlite3.Error,OSError,ValueError,KeyError,TypeError,IndexError,ArithmeticError,AttributeError):
        return False


def _queen_rejected_free(folder, identity, rows, entry, route, initializer):
    """只为本窗重入核对已被拒绝的免费续步。原日志、转换输入和次数不变。"""
    import sqlite3
    from contextlib import closing
    from decimal import Decimal
    from pg_settled_round import _config, queen_closed_choice
    p=Path(folder).resolve()
    if (identity['game_id']!='tes-84' or route[1:]!=('queen-of-bounty','v2') or len(initializer)!=1
            or p.name!=identity['batch_id'] or p.parent.parts[-3:]!=('game','fp','.fp-pending')):
        return rows
    prefix='/game-api/queen-of-bounty/v2/'
    def path(r):
        return urlsplit(r['url']).path.lower()
    def envelope(r):
        return _envelope(dict(r,has_body=True,read=lambda:_body(folder,r)))
    try:
        spins=[r for r in rows if r['method']=='POST' and path(r).endswith(('/spin','/spin/bonus'))]
        tail=[]
        for r in reversed(spins):
            try:
                si=envelope(r)['si']
            except GameResponseError as exc:
                doc=exc.reply or {}
                if str((doc.get('err') or {}).get('cd'))!='1034':
                    return rows
                rejected=doc['dt']['si']
                denied=r
                break
            if si['st']==1:
                return rows
            tail.append((r,si))
        else:
            return rows
        if (path(denied)!=prefix+'spin' or rejected['st'] not in (21,22)
                or rejected['tb']!=0 or rejected['tbb']!=0):
            return rows
        prior=[]
        for r in reversed(spins):
            if r['id']>=denied['id']:
                continue
            si=envelope(r)['si']
            prior.append((r,si))
            if si['st']==1:
                break
        prior.reverse()
        saved=prior[-1][1]
        if (saved['nst']!=rejected['st'] or rejected['psid']!=saved['psid']
                or int(rejected['sid'])<=int(saved['sid']) or not saved.get('fs')
                or prior[-1][0]['fp_rule_entry_row']!=denied['fp_rule_entry_row']):
            return rows
        if any(r.get('fp_window_id',identity['window_id'])!=identity['window_id']
               or r.get('fp_batch_id',identity['batch_id'])!=identity['batch_id']
               for r in [entry,*initializer,denied,*(row for row,_ in prior+tail)]):
            return rows
        sequence=prior+tail[::-1]
        chain=[x for _,x in sequence]
        if (not queen_closed_choice(chain,ongoing=chain[-1]['nst']!=1)
                or chain[0]['sid']!=chain[0]['psid'] or chain[0]['tb']<=0
                or any(x['psid']!=saved['psid'] or (x['cs'],x['ml'])!=(saved['cs'],saved['ml'])
                       or _key(r['url'])[0]!=route[0]
                       or path(r)!=prefix+('spin/bonus' if x['st']==3 else 'spin') for r,x in sequence)
                or any(a['nst']!=b['st'] or a['bl']!=b['blb'] or int(a['sid'])>=int(b['sid'])
                       for a,b in zip(chain,chain[1:]))):
            return rows
        end=tail[-1][0]['id'] if tail else initializer[0]['id']
        infos=[(r,envelope(r)) for r in rows if r['id']>prior[0][0]['fp_rule_entry_row']
               and path(r)==prefix+'gameinfo/get']
        infos.append((initializer[0],_envelope(initializer[0])))
        bridges=[info for r,info in infos if denied['id']<r['id']<=end]
        if (not bridges or any(i['ls']['si']!=saved or i['bl']!=saved['bl'] for i in bridges)
                or any(_config(i,route[1:])!=_config(bridges[0],route[1:]) for _,i in infos)
                or any(_key(r['url'])[0]!=route[0] for r,_ in infos)
                or _key(denied['url'])[0]!=route[0]):
            return rows
        docs={r['id']:r for r in rows if r['type']=='document'}
        for nav in {r['fp_rule_entry_row'] for r,_ in sequence+infos} - {entry['id']}:
            if (_key(docs[nav]['url'])!=_key(entry['url'])
                    or hashlib.sha256(_body(folder,docs[nav])).hexdigest()!=entry['sha']):
                return rows
        ledger=window_ledger(p.parents[3],identity)
        with closing(sqlite3.connect(ledger.as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
            receipts=db.execute("""SELECT bet_id,bet_units,win_units,balance_after
                FROM receipts JOIN wallets USING(game_id,player_name)
                WHERE window_id=? AND game_id='84' AND (parent_bet_id=? OR bet_id=?)""",
                (identity['window_id'],saved['psid'],rejected['sid'])).fetchall()
        # 同次重入的后续派彩可能已到账。仅剔除该导航中有成功原件逐笔对应的后来回执。
        if not tail and len(receipts)>sum(bool(x['tb'] or x['tw']) for x in chain):
            later=set()
            for r in _journal_rows(folder,identity,float('inf')):
                if (r['id']<=end or r.get('fp_rule_entry_row')!=entry['id']
                        or _key(r['url'])[0]!=route[0] or path(r)!=prefix+'spin' or r.get('state')!='complete'):
                    continue
                x=envelope(r)['si']
                if x['psid']!=saved['psid']:
                    break
                if str(x['sid'])!=str(rejected['sid']) and int(x['sid'])>int(saved['sid']) and not x['tb']:
                    later.add((str(x['sid']),0,Decimal(str(x['tw']))*10000,Decimal(str(x['bl']))*10000))
            receipts=[r for r in receipts if tuple(r) not in later]
        expected={str(x['sid']):tuple(Decimal(str(x[k]))*10000 for k in ('tb','tw','bl'))
                  for x in chain if x['tb'] or x['tw']}
        if (str(rejected['sid']) in expected or len(receipts)!=len(expected)
                or {str(k):(b,w,a) for k,b,w,a in receipts}!=expected):
            return rows
        return [r for r in rows if r['id']!=denied['id']]
    except (sqlite3.Error,OSError,ValueError,KeyError,TypeError,IndexError,ArithmeticError,AttributeError):
        return rows


def rejected_reentry_detail(folder, rows, route, current, info_row, codec=None):
    """只说明同窗最后一次 Spin 的业务拒绝。钱包是否扣款须从同窗流水另行核对。"""
    origin, slug, version = route
    last = next((r for r in reversed(rows) if r.get('method') == 'POST'
                 and urlsplit(r['url']).path.lower().endswith('/spin')), None)
    if not last or _key(last['url']) not in {(origin, f'/game-api/{slug}/{version}/{a}') for a in ('Spin','spin')}:
        return None
    try:
        raw = _body(folder, last)
        if codec:
            codec.response(raw, False)
        else:
            _envelope(dict(last, has_body=True, read=lambda:raw))
    except GameResponseError as error:
        doc = error.reply or {}
        if str((doc.get('err') or {}).get('cd')) != '1034':
            return None
        previous = current['ls']['si'].get('sid')
        rejected = ((doc.get('dt') or {}).get('si') or {}).get('sid')
        if not previous or not rejected or str(rejected) == str(previous):
            return None
        return (f"本窗 Spin 第 {last['id']} 行返回厂商拒绝 1034，重入 GameInfo 第 {info_row} 行显示另一个局号。"
                "请按被拒回包中的局号对账本窗钱包，保留扣注、派彩与重入余额，核清后再恢复。")
    return None


def terminal_amounts(chain,receipts,*,require_last=True):
    from decimal import Decimal
    def units(v):
        n=Decimal(str(v))*10000
        if not n.is_finite() or n!=int(n):
            raise ValueError('金额精度不符')
        return int(n)
    if len(chain)<3 or len({str(s['sid']) for s in chain})!=len(chain):
        return False
    expected={}
    total=0
    for i,s in enumerate(chain):
        bet,win,before,charged,after=map(units,(s['tb'],s['tw'],s['blb'],s['blab'],s['bl']))
        total+=win
        if (s['st']!=(4 if i else 1) or s['nst']!=(4 if i+1<len(chain) else 1)
                or s['psid']!=chain[0]['sid'] or s.get('fs') or bet<0 or win<0 or (bet>0)!=(i==0)
                or before-bet!=charged or charged+win!=after or total!=units(s['aw'])
                or i and (before!=units(chain[i-1]['bl']) or int(s['sid'])<=int(chain[i-1]['sid']))):
            return False
        if bet or win:
            expected[str(s['sid'])]=(bet,win,after)
    return ((not require_last or str(chain[-1]['sid']) in expected) and len(receipts)==len(expected)
            and {str(k):(b,w,a) for k,b,w,a in receipts}==expected)


def terminal_witness(folder,identity,initializer,chain,*,continuation=False):
    import sqlite3
    from contextlib import closing
    p=Path(folder).resolve()
    if (identity['game_id'] not in ('tes-2075272','tes-35','tes-1529867','tes-79','tes-1635221','tes-2090174','tes-84','tes-120','tes-135','tes-119') or p.name!=identity['batch_id']
            or p.parent.parts[-3:]!=('game','fp','.fp-pending') or len(initializer)!=1):
        return None
    try:
        ledger=window_ledger(p.parents[3],identity)
        with closing(sqlite3.connect(ledger.as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
            receipts=db.execute('''SELECT bet_id,bet_units,win_units,balance_after
                FROM receipts JOIN wallets USING(game_id,player_name)
                WHERE window_id=? AND game_id=? AND parent_bet_id=?''',
                (identity['window_id'],identity['game_id'][4:],str(chain[0]['psid' if continuation else 'sid']))).fetchall()
    except (sqlite3.Error,ValueError):
        return None
    if identity['game_id'] in ('tes-79','tes-1635221','tes-2090174','tes-84','tes-135','tes-119'):
        from decimal import Decimal
        if identity['game_id'] in ('tes-2090174','tes-135'):
            # 重放中间步骤时，仅对照当时的区间。结清时不能忽略额外回执。
            if continuation:
                receipts=[r for r in receipts if int(r[0])>=int(chain[0]['sid'])]
            if chain[-1]['nst']!=1:
                receipts=[r for r in receipts if int(r[0])<=int(chain[-1]['sid'])]
        expected={str(s['sid']):tuple(Decimal(str(s[k]))*10000 for k in ('tb','tw','bl'))
                  for s in chain if s['tb'] or s['tw']}
        if len(receipts)==len(expected) and {str(k):(b,w,a) for k,b,w,a in receipts}==expected:
            return dict(game_info=initializer[0]['id'],wallet_receipts=len(receipts))
        return None
    if identity['game_id']=='tes-35':
        from pg_settled_round import hallow_closed_bonus
        from decimal import Decimal
        if not hallow_closed_bonus(chain,ongoing=True) or chain[-1]['tw']<=0:
            return None
        # 只对照重入之前的扣注和派彩。后续奖励的回执单独核对，旧局仍保持进行中。
        actual=[r for r in receipts if int(r[0])<=int(chain[-1]['sid'])]
        expected={str(s['sid']):tuple(Decimal(str(s[k]))*10000 for k in ('tb','tw','bl'))
                  for s in chain if s['tb'] or s['tw']}
        if len(actual)==len(expected) and {str(k):(b,w,a) for k,b,w,a in actual}==expected:
            return dict(game_info=initializer[0]['id'],wallet_receipts=len(actual))
        return None
    # 本款末步可以零派彩。缺口所在的中间步必须有派彩，且整局所有收支必须逐笔吻合。
    if terminal_amounts(chain,receipts,require_last=identity['game_id'] not in ('tes-1529867','tes-120')):
        return dict(game_info=initializer[0]['id'],wallet_receipts=len(receipts))


def confirm_settled_entry(folder, identity, entry, route, initializer, codec=None, schema=None, issues=None):
    """核对同窗重入。进行中的奖励只供追踪，结清后才能作为新入场证据。"""
    try:
        rows = _journal_rows(folder, identity, entry['id'])
        rows=_queen_rejected_free(folder,identity,rows,entry,route,initializer)
        current=[_envelope(r) for r in initializer]
        try:
            proof=check_stored_round(folder,identity['game_id'],rows,entry,route,current,codec,schema,
                                     read_body=_body,terminal_receipt=lambda chain:terminal_witness(folder,identity,initializer,chain))
        except GameResponseError:
            if issues is not None and current:
                reason=rejected_reentry_detail(folder,rows,route,current[-1],initializer[-1]['id'],codec)
                if reason:
                    issues.append(reason)
            return None
        if proof:
            for r in initializer:
                if (r['id']<=entry['id'] or r.get('fp_rule_entry_row',entry['id'])!=entry['id']
                        or r.get('fp_window_id',identity['window_id'])!=identity['window_id']
                        or r.get('fp_batch_id',identity['batch_id'])!=identity['batch_id']):
                    return None
        if proof and not proof['open_free']:
            proof['live_opening']={**identity,'entry_row':entry['id'],'entry_sha256':entry['sha'],
                                  'origin':route[0],'info_path':f'/game-api/{route[1]}/{route[2]}/GameInfo/Get',
                                  'rows':[live_info_stamp(r,d) for r,d in zip(initializer,current)]}
        return proof
    except (OSError, ValueError, KeyError, TypeError, IndexError, ArithmeticError):
        return None


def live_openings_for(protocol, requests):
    proof=protocol.get('warm_entry_round') or {}
    scope=proof.get('live_opening') or {}
    keys=('game_id','window_id','batch_id','entry_row','entry_sha256')
    refs=[proof.get(k) for k in ('source_entry_row','source_paid_row','source_last_spin_row')]+[scope.get('entry_row')]
    source_sha=proof.get('source_sha256')
    if (proof.get('open_free') is not False or not scope.get('rows')
            or not all(type(v) is int for v in refs) or not (0<refs[0]<=refs[1]<refs[2]<refs[3])
            or type(proof.get('steps')) is not int or proof['steps']<2
            or not isinstance(source_sha,str) or len(source_sha)!=64 or any(c not in '0123456789abcdef' for c in source_sha)
            or any(not protocol.get(k) or scope.get(k)!=protocol[k] for k in keys)):
        return ()
    rows=[r for r in requests if r['method']=='POST' and
          (m:=GAME.fullmatch(urlsplit(r['url']).path)) and m[3]=='GameInfo/Get']
    expected=(scope['origin'],scope['info_path'])
    if not rows or any(_key(r['url'])!=expected or r['id']<=scope['entry_row']
                       or r.get('fp_window_id',scope['window_id'])!=scope['window_id']
                       or r.get('fp_batch_id',scope['batch_id'])!=scope['batch_id']
                       or r.get('fp_rule_entry_row',scope['entry_row'])!=scope['entry_row'] for r in rows):
        return ()
    if [r['id'] for r in rows]!=[stamp[0] for stamp in scope['rows']]:
        return ()
    return tuple(tuple(stamp) for stamp in scope['rows'])


def check_round(folder, game_id, rows, entry, route, current_infos, codec=None, schema=None):
    return check_stored_round(folder, game_id, rows, entry, route, current_infos, codec, schema, read_body=_body)
