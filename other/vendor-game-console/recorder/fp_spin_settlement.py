"""从同一录制的已落盘原包恢复结算位置。回执由工作台另行持锁核对。"""
from decimal import Decimal
import hashlib
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
import re
from urllib.parse import urlsplit

from fp_settled_entry import _body, _journal_rows, window_ledger
from offline_samples import GAME, VERIFY, _envelope, _session
from pg_capture import capture_codec


def _units(amount):
    value = Decimal(str(amount)) * 10000
    if not value.is_finite() or not 0 <= value < 2**53 or value != value.to_integral_value():
        raise ValueError('金额超出钱包可核对范围')
    return int(value)


def _sid(value):
    sid = str(value)
    if not re.fullmatch(r'[1-9][0-9]{0,23}', sid):
        raise ValueError('局号无效')
    return sid


def _paid_tail_receipt(folder, identity, missed, info, previous, current):
    """只识别已计数的末笔普通局。核对两笔相邻实收，正式转换仍缺原 Spin。"""
    root = Path(folder).resolve()
    if root.name != identity['batch_id'] or root.parent.parts[-3:] != ('game','fp','.fp-pending'):
        return False
    if (previous['nst'] != 1 or current['st'] != 1 or current['nst'] != 1
            or _sid(current['sid']) != _sid(current['psid'])
            or int(current['sid']) <= int(previous['sid'])
            or current.get('fs') or current.get('imw') or _units(current['tw']) != 0
            or not _units(current['tb']) or _units(current['tb']) != _units(previous['tb'])
            or _units(current['blb']) != _units(previous['bl'])
            or _units(current['blab']) != _units(current['bl'])
            or _units(current['blb']) - _units(current['tb']) != _units(current['bl'])):
        return False
    start, end = (datetime.fromisoformat(x['started'].replace('Z','+00:00')) for x in (missed,info))
    if not start.tzinfo or not end.tzinfo:
        return False
    ledger = window_ledger(root.parents[3],identity)
    with closing(sqlite3.connect(ledger.as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
        rows = db.execute("""SELECT bet_id,parent_bet_id,bet_units,win_units,balance_after,updated_at
            FROM receipts JOIN wallets USING(game_id,player_name)
            WHERE window_id=? AND game_id=? AND closed_at IS NULL
            ORDER BY receipts.rowid DESC LIMIT 2""",
            (identity['window_id'],identity['game_id'][4:])).fetchall()
    expected = [(_sid(i['sid']),_sid(i['psid']),_units(i['tb']),_units(i['tw']),_units(i['bl']))
                for i in (current,previous)]
    return ([r[:5] for r in rows] == expected and
            rows[1][5] <= start.timestamp()*1000 <= rows[0][5] < end.timestamp()*1000)


def settled_checkpoint(folder, identity, navigation, paid_rounds=1):
    """证明末局闭合，以及跨重入的 GameInfo 没有换盘。只接受实际捕获的 HTTP 响应。"""
    try:
        return _checkpoint(folder, identity, navigation, paid_rounds)
    except (OSError, ValueError, KeyError, StopIteration, TypeError, IndexError, ArithmeticError, sqlite3.Error):
        return None


def _checkpoint(folder, identity, navigation, paid_rounds=1):
    gid = identity['game_id'].removeprefix('tes-')
    rows = _journal_rows(folder, identity, float('inf'))
    spins = [r for r in rows if GAME.fullmatch(urlsplit(r['url']).path) and
             urlsplit(r['url']).path.lower().endswith('/spin')]
    if not spins or type(paid_rounds) is not int or not 0<paid_rounds<=len(spins):
        return
    last = next(r for r in reversed(spins) if r['state']=='complete')
    source = urlsplit(last['url'])
    slug, version, _ = GAME.fullmatch(source.path).groups()
    route = f'/game-api/{slug}/{version}/'
    if version not in ('v2', 'v4'):
        return
    # 赏金女王的选档是同一母局内的零投注步骤，跨导航恢复必须保留它。
    queen = (gid,slug,version)==('84','queen-of-bounty','v2')
    choice_path = route+'Spin/Bonus'
    if queen:
        spins = sorted(spins+[r for r in rows if urlsplit(r['url']).path==choice_path],key=lambda r:r['id'])
        if spins[-1]['id']>last['id']:
            return
    start = next(r for r in rows if r['id'] == navigation)
    docs = [r for r in rows if r['type']=='document' and urlsplit(r['url']).path==f'/{gid}/index.html']
    if not docs or docs[-1]['id'] != navigation or start not in docs:
        return
    infos = [r for r in rows if GAME.fullmatch(urlsplit(r['url']).path) and
             urlsplit(r['url']).path.endswith('/GameInfo/Get')]
    codec = None
    if version == 'v4':
        assets = []
        for row in rows:
            path = urlsplit(row['url']).path
            if path.startswith(f'/{gid}/assets/main/index.') and path.endswith('.js'):
                data = _body(folder, row)
                assets.append(dict(path=path, file=row['body'], source_sha256=hashlib.sha256(data).hexdigest(),
                                   output_bytes=len(data)))
        forms = {'application/x-www-form-urlencoded' in str(r['request_headers']).lower()
                 for r in (last, *infos[-1:])}
        codec, *_ = capture_codec(folder, dict(entry=dict(path=f'/{gid}/index.html'), assets=assets), int(gid), version, forms)

    def read(row, opening):
        address = urlsplit(row['url'])
        mime = 'application/octet-stream' if codec else 'application/json'
        choice=queen and not opening and address.path==choice_path
        expected=choice_path.lower() if choice else route.lower()+('gameinfo/get' if opening else 'spin')
        if (address[:2]!=source[:2] or address.path.lower()!=expected
                or row['method']!='POST' or row['mime'].partition(';')[0].lower()!=mime):
            raise ValueError('本窗的协议来源或格式已经变化')
        raw = _body(folder, row)
        dt = codec._response(raw, opening, controls_only=True) if codec else _envelope(
            dict(row, has_body=True, read=lambda: raw))
        if queen and not opening and (dt['si']['st']==3)!=choice:
            raise ValueError('选档步骤与原请求不一致')
        return dt, hashlib.sha256(raw).hexdigest()

    chain, failed = [], []
    remaining = paid_rounds
    for row in reversed(spins):
        orphaned = row['state']=='pending' and 0<(row.get('fp_rule_entry_row') or 0)<navigation
        if (row['state']=='failed' or orphaned) and not row.get('body') and urlsplit(row['url'])[:3]==source[:3]:
            failed.append(row['id'])
            continue
        doc, digest = read(row, False)
        chain.append((row, doc['si'], digest))
        if _units(doc['si']['tb']):
            remaining -= 1
            if not remaining:
                break
    if remaining:
        return
    chain.reverse()
    paid_row, paid, _ = chain[0]
    parent = _sid(paid['sid'])
    start_entry = paid_row.get('fp_rule_entry_row')
    terminal_gap=(gid=='2075272' and slug=='zombie-blasters' and version=='v4' and paid_rounds==1
                  and len(failed)==1 and last['id']<failed[0]<navigation and chain[-1][1]['nst']==4)
    if not start_entry or not _units(paid['tb']) or paid['st']!=1 or parent!=_sid(paid['psid']) or (chain[-1][1]['nst']!=1 and not terminal_gap):
        return
    entry_body = _body(folder, start)
    navigations = [r for r in docs if start_entry <= r['id'] <= navigation]
    if not navigations or navigations[0]['id'] != start_entry:
        return
    spin_entries = {r.get('fp_rule_entry_row') for r, _, _ in chain}
    if not spin_entries.issubset({r['id'] for r in navigations}):
        return
    configuration = None
    restored_positions = []
    paid_tail = None
    for entry in navigations:
        number = entry['id']
        if urlsplit(entry['url'])[:2]!=urlsplit(start['url'])[:2] or _body(folder, entry)!=entry_body:
            return
        initial = [r for r in infos if r.get('fp_rule_entry_row')==number and r['id']>number]
        verified = [r for r in rows if r.get('fp_rule_entry_row')==number and r['method']=='POST'
                    and r['id']>number and urlsplit(r['url']).path in VERIFY and
                    urlsplit(r['url'])[:2]==source[:2] and r['status']==200]
        if not initial or not verified:
            # 浏览器可能在初始化前结束一次加载。没有产生 Spin 的中间导航不作为任何回合的起点。
            if number!=navigation and number not in spin_entries:
                continue
            return
        for row in verified:
            _session(_envelope(dict(row, has_body=True, read=lambda: _body(folder, row))), int(gid), slug, '')
        prior = next(((r,si) for r, si, _ in reversed(chain) if r['id']<number), None)
        next_spin = next((r['id'] for r, _, _ in chain if r['id']>number), float('inf'))
        for row in initial:
            dt, digest = read(row, True)
            config = {k: v for k, v in dt.items() if k not in ('ls','bl')}
            if configuration is None:
                configuration = config
            if config!=configuration or row['id']>=next_spin:
                return
            if prior is not None:
                restored = dt['ls']['si']
                if _units(dt['bl'])!=_units(restored['bl']):
                    return
                if (restored != prior[1] and restored.get('st') == 1 and _units(restored['tb'])):
                    # 仅接受末尾唯一一笔缺响应、先前与恢复盘均已结束的普通付费局。
                    # 新的母局必须已经在原窗计数。工作台还会在钱包锁内重查末笔。
                    missed = spins[-1]
                    if ((gid,slug,version) not in (('107','legendary-monkey-king','v4'),
                                                  ('1850016','incan-wonders','v2'))
                            or paid_tail is not None or paid_rounds != 1 or len(chain) != 1
                            or failed != [missed['id']] or missed['method'] != 'POST'
                            or missed.get('fp_rule_entry_row') != start_entry
                            or not last['id'] < missed['id'] < number < row['id']
                            or len(initial) != 1 or prior[0]['id'] != last['id']
                            or not _paid_tail_receipt(folder,identity,missed,row,prior[1],restored)):
                        return
                    paid_tail = dict(request=missed['id'], gameInfo=row['id'], source='settled_game_info')
                    chain.append((row,restored,digest))
                    prior = (row,restored)
                if restored!=prior[1]:
                    # 只补对丢失响应的同父局零投注步骤，后续须有真实 Spin 并由钱包逐笔核对。
                    # 这条初始化证据仅用于恢复原窗。正式转换仍读取原来的 Spin 记录。
                    missing = [i for i in failed if prior[0]['id']<i<number]
                    if len(missing)!=1 or restored['tb']!=0 or restored['st']<=1:
                        return
                    if row['id']>=last['id']:
                        if not terminal_gap or restored['nst']!=1 or len(initial)!=1:
                            return
                        from fp_settled_entry import terminal_witness
                        full=[codec.response(_body(folder,r),False)['si'] for r,_,_ in chain]
                        full.append(codec.response(_body(folder,row),True)['ls']['si'])
                        if not terminal_witness(folder,identity,initial,full):
                            return
                    chain.append((row,restored,digest))
                    chain.sort(key=lambda step:step[0]['id'])
                    prior = (row,restored)
                restored_positions.append(row['id'])
    for missed in failed:
        next_spin = next((r['id'] for r in spins if r['id']>missed and r['state']=='complete'), float('inf'))
        if not any(missed<info<next_spin for info in restored_positions):
            return
    if queen:
        from pg_settled_round import queen_closed_choice,queen_waiting_choice
        from offline_samples import _spin
        groups=[]
        for _,step,_ in chain:
            if step['st']==1:
                groups.append([])
            groups[-1].append(step)
        for group in groups:
            if not any(x['st']==3 or x['nst']==3 for x in group):
                continue
            picks=[i for i,x in enumerate(group) if x['st']==3]
            if len(picks)!=1 or not queen_waiting_choice(group[:picks[0]]) or not queen_closed_choice(group):
                return
            for x in group:
                _spin(x,game=(slug,version))
                if (x['cs'],x['ml'])!=(group[0]['cs'],group[0]['ml']) or x['tb']!=x['tbb']:
                    return
    ledgers = []
    previous = None
    for index, (_, step, _) in enumerate(chain):
        sid = _sid(step['sid'])
        bet, win, before, post_bet, after = map(_units, (step[k] for k in ('tb','tw','blb','blab','bl')))
        if (before-bet!=post_bet or post_bet+win!=after or type(step['st']) is not int or type(step['nst']) is not int
                or index and (step['st']!=previous['nst'] or before!=_units(previous['bl']) or
                              int(sid)<=int(previous['sid']))):
            return
        if step['st']==1:
            if not bet or _sid(step['psid'])!=sid:
                return
            parent = sid
            ledger = []
            ledgers.append(dict(parent=parent,ledger=ledger))
        elif bet or _sid(step['psid'])!=parent:
            return
        if bet or win:
            ledger.append([sid, bet, win, after])
        previous = step
    terminal = chain[-1][1]
    if terminal['nst']!=1:
        return
    if paid_tail:
        if len(ledgers) != 2 or len(ledgers[-1]['ledger']) != 1:
            return
        # 上一笔只是连续性证据。当前恢复只交给工作台核对已经计入的最后一笔。
        ledgers = ledgers[-1:]
    return dict(entry=navigation, row=last['id'], stamp=chain[-1][2], terminalSid=_sid(terminal['sid']),
                hashes=[digest for _, _, digest in chain], settlements=ledgers, balance=terminal['bl'],
                **({'paidTail':paid_tail} if paid_tail else {}))
