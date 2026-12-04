"""用同窗前一完整父局的原始回包验证重入时的服务端盘面。"""
import hashlib
import math
from urllib.parse import urlsplit

from captured_client import _key
from offline_samples import GAME, VERIFY, _envelope, _gameinfo, _session, _spin


def archived_irish_openings(folder, rows, session, entry_id):
    return archived_paid_cascade_openings(folder,rows,session,entry_id,
        site='tes-60',slug='leprechaun-riches',
        entry_asset=('/60/index.html','c1c31b2893ac75ae6e3edc0ec926314da7727ebfb9f4db001fd4c6c0b70824f2'),
        main_asset=('/60/assets/main/index.d5f5d.js','0b91af93d27093338321a1b1658c9f925cbe13f535afd8cdc31e0266b32c0403'))


def archived_aztec_openings(folder, rows, session, entry_id):
    return archived_paid_cascade_openings(folder, rows, session, entry_id, site='tes-87', slug='treasures-of-aztec',
        entry_asset=('/87/index.html', 'c6cd80e6f90ee5a6f3896e65b0fc0212ca126a68c4a329626d25dfd1202eae43'),
        main_asset=('/87/assets/main/index.af428.js', '890bc086dd9111ffb21fa7dd31e44bdcca5358963b2795afba1607c64e2c2dc3'),
        recorded=True)


def archived_paid_cascade_openings(folder, rows, session, entry_id, *, site, slug, entry_asset, main_asset, recorded=False):
    """只用本录制紧邻的上一导航，证明本版 GameInfo 原样返回已结清的付费连消。"""
    from captured_client import _key
    from offline_samples import GAME, _envelope, live_info_stamp
    from reader import _body_path, _disk_body

    def read_body(root, r):
        if r.get('state') != 'complete' or r['status'] != 200 or not r.get('sha256'):
            raise ValueError('归档缺少已写盘的成功响应')
        return _disk_body(_body_path(root, r['body']), r['size'], r['sha256'])

    try:
        if (not session.get('fp_window_id') or (session.get('target_game') or {}).get('site') != site or
                any(r['fp_batch_id'] != session['id'] or r.get('fp_window_id', session['fp_window_id']) != session['fp_window_id']
                    for r in rows)):
            return ()
        ids = [r['fp_row_id'] for r in rows]
        if any(type(i) is not int for i in ids) or ids != sorted(set(ids)) or entry_id not in ids:
            return ()
        index = ids.index(entry_id)
        entry = rows[index]
        # 厂商 /entry.html 是同一次启动的中转页，实际游戏导航在下一个数字入口。
        docs = [i for i, r in enumerate(rows) if r.get('type') == 'document' and not
                (r['method'] == 'GET' and urlsplit(r['url']).path == '/entry.html' and
                 r.get('fp_rule_entry_row') is None and r.get('state') == 'complete' and r.get('status') == 200)]
        if index not in docs or docs[0] == index:
            return ()
        n = docs.index(index)
        prior = rows[docs[n-1]:index]
        current = rows[index:docs[n+1] if n+1 < len(docs) else len(rows)]
        def matching_entry(r):
            return (_key(r['url']) == _key(entry['url']) and urlsplit(r['url']).path == entry_asset[0] and
                    r['method'] == 'GET' and r['fp_rule_entry_row'] == r['fp_row_id'] and r.get('sha256') == entry_asset[1])
        if not matching_entry(entry) or not matching_entry(prior[0]):
            return ()
        # 浏览器可能复用缓存，需在本录制中确实有过同版主脚本，期间入口也必须一致。
        scripts = [i for i,r in enumerate(rows[:index+1]) if urlsplit(r['url']).path.startswith(main_asset[0].rsplit('index.',1)[0] + 'index.')
                   and urlsplit(r['url']).path.endswith('.js')]
        if not scripts:
            return ()
        script = rows[scripts[-1]]
        if (urlsplit(script['url']).path, script.get('sha256')) != main_asset:
            return ()
        if any(not matching_entry(rows[i]) for i in docs if scripts[-1] < i <= index):
            return ()
        read_body(folder, script)
        read_body(folder, entry)
        if any(r.get('fp_rule_entry_row') != prior[0]['fp_row_id'] for r in prior if GAME.fullmatch(urlsplit(r['url']).path)):
            return ()
        current_info = [r for r in current if r['method']=='POST' and (m:=GAME.fullmatch(urlsplit(r['url']).path))
                        and m[3] == 'GameInfo/Get']
        if not current_info:
            return ()
        origin, path = _key(current_info[0]['url'])
        if path != f'/game-api/{slug}/v2/GameInfo/Get' or any(
                r['fp_rule_entry_row'] != entry_id or _key(r['url']) != (origin, path) for r in current_info):
            return ()
        # 本次只验证普通付费连消末步；未结束的奖励或其他阶段必须走各自的证明。
        checked = [dict(r, id=r['fp_row_id'], sha=r['sha256'], has_body=True,
                        read=lambda row=r: read_body(folder,row)) for r in current_info]
        infos = [_envelope(r) for r in checked]
        for info in infos:
            s = info['ls']['si']
            if (s['st'],s['nst'],s['tb'],s['tbb'],s['tw'],s['fs']) != (4,1,0,0,0,None):
                return ()
        proof = check_round(folder,site,[dict(r,id=r['fp_row_id']) for r in prior],
                            dict(entry,id=entry_id,sha=entry['sha256']),(origin,slug,'v2'),
                            infos,read_body=read_body)
        if not proof or proof['open_free'] or proof['source_entry_row'] != prior[0]['fp_row_id']:
            return ()
        stamps = tuple(live_info_stamp(r,d) for r,d in zip(checked,infos))
        if recorded:
            # 寻宝黄金城的录制原件同时保存了窗号/录制/导航和上一局的证明，独立复核后再比对。
            evidence = session.get('protocol_evidence') or {}
            identity = {'game_id':site, 'batch_id':session['id'], 'window_id':session['fp_window_id'], 'entry_row':entry_id}
            witness = evidence.get('warm_entry_round') or {}
            opening = witness.get('live_opening') or {}
            if (any(evidence.get(k) != v or opening.get(k) != v for k,v in identity.items()) or
                    any(witness.get(k) != v for k,v in proof.items()) or
                    (opening.get('entry_sha256'), opening.get('origin'), opening.get('info_path')) != (entry_asset[1],origin,path) or
                    opening.get('rows') != [list(s) for s in stamps]):
                return ()
        return stamps
    except (ValueError, KeyError, OSError, TypeError, IndexError, ArithmeticError, AttributeError):
        return ()


def _config(info, game):
    return {k:v for k,v in _gameinfo(info, game).items() if k != 'ls'}


def rabbit_counts(si):
    # 金钱兔 v4 的八步奖励包含付费首步。二进制回包可省略值为零的余次和累计派彩。
    free = si.get('fs')
    if not isinstance(free,dict) or set(free)-{'ts','s','aw'}:
        return None
    left = free.get('s',0)
    if (type(left) is not int or not 0 <= left <= 7 or type(free.get('ts')) is not int
            or free['ts'] != 8 or len(si.get('rl') or []) != 12
            or type(si.get('st')) is not int or type(si.get('nst')) is not int
            or si['st'] != (1 if left == 7 else 2) or si['nst'] != (2 if left else 1)):
        return None
    amounts = [si.get(k) for k in ('tb','tbb','tw','aw','blb','blab','bl','np')] + [free.get('aw',0)]
    if any(type(x) not in (int,float) or not math.isfinite(x) for x in amounts):
        return None
    bet,base,win,total,before,post,after,net,award = amounts
    if (min(bet,win,total,before,post,after)<0 or bet!=base or (bet>0)!=(left==7)
            or total!=award or total<win or left==7 and total!=win
            or any(abs(d)>.00001 for d in (before-bet-post,post+win-after,win-bet-net))):
        return None
    return 8,left,0


def warm_free_counts(si, game):
    if game==('fortune-rabbit','v4'):
        return rabbit_counts(si)
    if game==('mr-hallow-win','v2'):
        b=si.get('bns') or {}
        total,left=b.get('ts'),b.get('s')
        if (type(total)!=int or total not in (8,12,20) or type(left)!=int or not 0<=left<=total
                or si.get('fs') is not None or len(si['rl'])!=20 or si['nst']!=(3 if left else 1)
                or si['st']!=(1 if left==total else 3) or si['tb']!=si.get('tbb') or si['tw']<0
                or not isinstance(b.get('aw'),(int,float)) or b['aw']<0):
            return None
        if left<total and (si['tb'] or si.get('sc')!=0 or 1 in si['rl'] or si.get('fstc')!={'3':total-left}):
            return None
        return total,left,0
    free=si.get('fs')
    if not isinstance(free,dict):
        return None
    if game==('wild-bounty-showdown','v4'):
        # 本版二进制回包省略值为零的余次及免费累计。只核对已见三枚触发的十次奖励。
        left=free.get('s',0)
        earned=free.get('aw',0)
        if (set(free)-{'s','ts','aw'} or type(free.get('ts')) is not int or free['ts']!=10
                or type(left) is not int or not 0<=left<=10 or len(si['rl'])!=24
                or type(earned) not in (int,float) or not 0<=earned<=si['aw']
                or si['tb']!=si['tbb'] or si['tw']<0 or si['np']!=round(si['tw']-si['tb'],4)
                or not math.isclose(si['blb']-si['tb'],si['blab'],abs_tol=.00001,rel_tol=0)
                or not math.isclose(si['blab']+si['tw'],si['bl'],abs_tol=.00001,rel_tol=0)):
            return None
        if si['st'] in (1,4):
            paid=si['st']==1
            if (left!=10 or earned or si['tw'] or si['nst']!=21 or si.get('sc')!=3 or si['rl'].count(1)!=3
                    or (si['sid']==si['psid'])!=paid or (si['tb']<=0 if paid else si['tb']!=0)):
                return None
        elif (si['st'] not in (21,22) or left==10 or si['tb'] or si['sid']==si['psid']
              or earned<si['tw'] or si['nst']!=(22 if si['tw'] else 21 if left else 1)):
            return None
        return 10,left,0
    if game in (('spirited-wonders','v2'), ('gemstones-gold','v2')):
        # 仅覆盖同版已见的三枚触发、无加局的十次免费奖励。重入不计新付费局。
        gems = game[0]=='gemstones-gold'
        if (len(si['rl']) != (30 if gems else 28) or si.get('tbb') != si['tb']
                or any(type(free.get(k)) is not int for k in ('ts','s','as'))
                or free['ts']!=10 or free['as']!=0 or not 0<=free['s']<=10
                or not math.isclose(si['blb']-si['tb'],si['blab'],abs_tol=.00001,rel_tol=0)
                or not math.isclose(si['blab']+si['tw'],si['bl'],abs_tol=.00001,rel_tol=0)):
            return None
        if gems:
            from pg_json_fields import read_extension
            try:
                if not read_extension(game,'fs',free,si):
                    return None
            except (ValueError, TypeError, KeyError):
                return None
        elif (set(free)!={'as','s','aw','ts'} or free['aw']!=si.get('aw')
              or not 0<=si['tw']<=free['aw']):
            return None
        if si['st'] in (1,4):
            if (si['st']!=(4 if gems else 1) or si['nst']!=21 or free['s']!=10 or free['aw']!=0
                    or si.get('sc')!=3 or si['rl'].count(1)!=3
                    or (si['tb']!=0 if gems else si['tb']<=0)
                    or (si['sid']==si['psid'])==gems):
                return None
        elif (si['st'] not in (21,22) or si['tb']!=0 or si['sid']==si['psid'] or free['s']==10
              or si['nst'] not in (22,21 if free['s'] else 1)):
            return None
        return 10,free['s'],0
    if game == ('the-queens-banquet','v2'):
        # 仅跟踪本款仍在推进的免费局。与普通连消分开核对免费累计和钱包。
        from pg_json_fields import read_extension
        try:
            if (not read_extension(game,'fs',free,si) or si['tb'] != si['tbb']
                    or (si['tb'] > 0) != (si['st'] == 1) or si['tb'] < 0
                    or not math.isclose(si['blb']-si['tb'],si['blab'],abs_tol=.00001,rel_tol=0)
                    or not math.isclose(si['blab']+si['tw'],si['bl'],abs_tol=.00001,rel_tol=0)):
                return None
        except (ValueError,TypeError,KeyError):
            return None
        return free['ts'], free['s'], free['as']
    if game in (('zombie-outbreak','v2'),('gladiators-glory','v2')):
        # 仅跟踪各自原包已证实的固定次数奖励。连消中间金额不能提前记为到账。
        from pg_json_fields import read_extension
        try:
            if read_extension(game,'fs',free,si) is None:
                return None
        except (ValueError,TypeError,KeyError):
            return None
        gladiator=game[0]=='gladiators-glory'
        total=10 if gladiator else 15
        if (free['ts']!=total or free['as'] or (not gladiator and free['rc'])
                or si['tb']!=si.get('tbb') or si['nst'] not in (1,21,22)
                or not math.isclose(si['blb']-si['tb'],si['blab'],abs_tol=.00001,rel_tol=0)
                or not math.isclose(si['blab']+si['tw'],si['bl'],abs_tol=.00001,rel_tol=0)):
            return None
        if si['st'] in (1,4):
            paid=si['st']==1
            if (si['nst']!=21 or free['s']!=total or si.get('sc')!=3 or si['rl'].count(1)!=3
                    or free['aw'] or free['ssaw'] or (si['sid']==si['psid'])!=paid
                    or (si['tb']<=0 if paid else si['tb']!=0)):
                return None
        elif (si['st'] not in (21,22) or si['tb'] or si['sid']==si['psid'] or free['s']>=total
              or gladiator and si['nst']==22 and si['tw']!=0):
            return None
        extra=0
    elif game==('lucky-clover-riches','v2'):
        if len(si['rl'])!=30 or si['nst'] not in (1,21,22):
            return None
        if si['st']==1:
            if (si['nst']!=21 or si['tb']<=0 or si.get('tbb')!=si['tb'] or
                    si['sid']!=si['psid'] or free.get('s')!=free.get('ts') or free.get('aw')!=0):
                return None
        elif si['st']==4:
            # 连消最后一步可从普通局进入免费局，免费累计奖从零开始。
            scatters=si['rl'].count(1)
            if (si['nst']!=21 or si['tb']!=0 or si.get('tbb')!=0 or si['sid']==si['psid']
                    or scatters<3 or si.get('sc')!=scatters or free.get('ts')!=15+2*(scatters-3)
                    or free.get('s')!=free.get('ts') or free.get('as')!=0 or free.get('aw')!=0):
                return None
        elif si['st'] not in (21,22) or si['tb']!=0 or si.get('tbb')!=0:
            return None
        extra=free.get('as')
    elif game in (('anubis-wrath','v2'),('dreams-of-macau','v2')):
        # 只核对正在进行的免费回合，不能把恢复时的首盘当作新付费局。
        macau=game[0]=='dreams-of-macau'
        if (len(si['rl'])!=(30 if macau else 20) or si['nst'] not in (1,21,22)
                or si.get('tbb')!=si['tb'] or 'aw' not in free):
            return None
        extra=free.get('nosa' if macau else 'as')
        if type(extra) is not int or type(free.get('s')) is not int:
            return None
        if si['st'] in (1,4):
            paid=si['st']==1
            sc=si.get('sc')
            if (si['nst']!=21 or (si['sid']==si['psid'])!=paid
                    or (si['tb']<=0 if paid else si['tb']!=0) or type(sc) is not int
                    or sc<(4 if macau else 3) or free.get('aw')!=0):
                return None
            count=15+2*(sc-4) if macau else 15+3*(sc-3)
            if free.get('ts')!=count or free['s']!=count or extra!=(count if macau else 0):
                return None
            if macau and (si['tw']!=0 or free.get('m')!=1 or free.get('nm')!=1):
                return None
            if not macau and si['rl'].count(1)!=sc:
                return None
        elif si['st'] not in (21,22) or si['tb']!=0 or si['sid']==si['psid']:
            return None
    elif game==('leprechaun-riches','v2'):
        if len(si['rl'])!=36 or si['nst'] not in (1,21,22) or 'aw' not in free:
            return None
        extra=free.get('nosa')
        if si['st'] in (1,4):
            scatters=si['rl'].count(1)
            paid_start=si['tb']>0 and si['sid']==si['psid'] if si['st']==1 else si['tb']==0
            if (not paid_start or scatters<4 or si['nst']!=21 or si['tw']!=0 or extra!=15+2*(scatters-4)
                    or free.get('s')!=extra or free.get('ts')!=extra or free.get('aw')!=0
                    or free.get('m')!=1 or free.get('nm')!=1 or si.get('tbb')!=si['tb']):
                return None
        elif si['st'] not in (21,22) or si['tb']!=0 or si.get('tbb')!=0:
            return None
    elif si['tb']!=0 or si.get('tbb')!=0:
        return None
    elif game==('genies-3-wishes','v4'):
        if len(si['rl'])!=15 or si['st'] not in (3,21) or si['nst'] not in (1,21):
            return None
        extra=free.get('as',0)
    elif game==('monkeys-wild-party','v4'):
        # 本版省略零余次和零累计。非零派彩继续连消，连消本身不消耗次数。
        from decimal import Decimal
        left=free.get('s',0)
        win=Decimal(str(si['tw']))
        if (set(free)-{'ts','s','aw'} or free.get('ts')!=8 or si['st'] not in (21,22)
                or si['tb'] or si['tbb'] or win<0 or si['np']!=si['tw']
                or si['blb']!=si['blab'] or Decimal(str(si['blab']))+win!=Decimal(str(si['bl']))
                or si['nst']!=(22 if win else 21 if left else 1)):
            return None
        extra=0
    elif game==('wild-bandito','v4'):
        if len(si['rl'])!=25 or si['st'] not in (4,21,22) or si['nst'] not in (1,21,22):
            return None
        extra=0
    else:
        return None
    total,remaining=free.get('ts'),free.get('s',0)
    if (any(type(n) is not int for n in (total,remaining,extra)) or not 0<total or
            not 0<=remaining<=total or not 0<=extra<=total or si['nst']==21 and not remaining
            or si['nst']==1 and (remaining or extra)):
        return None
    return total,remaining,extra


def hallow_closed_bonus(steps,*,ongoing=False):
    """按原局逐步核对。进行中的前缀只供追踪奖励，不能用于验收。"""
    import math
    first=steps[0]
    sc=first['rl'].count(1)
    total={3:8,4:12,5:20}.get(sc)
    if not total or first['sc']!=sc or not (1<=len(steps)<=total if ongoing else len(steps)==total+1):
        return False
    def equal(a,b):
        return math.isclose(a,b,abs_tol=.00001,rel_tol=0)
    award=0
    for i,s in enumerate(steps):
        b=s.get('bns')
        if (not isinstance(b,dict) or b.get('ts')!=total or b.get('s')!=total-i or s.get('fs') is not None
                or s['st']!=(3 if i else 1) or s['nst']!=(3 if i<total else 1)
                or len(s['rl'])!=20 or s['tw']<0 or s['tb']!=s['tbb']
                or not equal(s['blb']-s['tb'],s['blab']) or not equal(s['blab']+s['tw'],s['bl'])):
            return False
        if i:
            prev=steps[i-1]
            if (s['tb']!=0 or s['sc'] or 1 in s['rl'] or s['fstc']!={'3':i}
                    or int(s['sid'])<=int(prev['sid']) or not equal(prev['bl'],s['blb'])):
                return False
            award+=s['tw']
        elif not equal(s['tb'],30*s['cs']*s['ml']) or s['tb']<=0:
            return False
        if not equal(b.get('aw',-1),award) or not equal(s['aw'],first['tw']+award):
            return False
    return True


def macau_complete_free(chain):
    """只核实本窗已结清的免费局，规则缺口仍由正式转换独立报告。"""
    from decimal import Decimal
    if len(chain)<3 or chain[0]['st']!=1 or chain[0]['nst']!=4 or chain[0]['tb']<=0 or chain[0].get('fs'):
        return False
    total=free_win=Decimal(0)
    previous=None
    for pos,s in enumerate(chain):
        amount=lambda key:Decimal(str(s[key]))
        total+=amount('tw')
        if (s['psid']!=chain[0]['sid'] or (s['cs'],s['ml'])!=(chain[0]['cs'],chain[0]['ml'])
                or amount('tw')<0 or amount('aw')!=total or amount('blb')-amount('tb')!=amount('blab')
                or amount('blab')+amount('tw')!=amount('bl') or pos and (s['tb']!=0
                or s['st']!=previous['nst'] or int(s['sid'])<=int(previous['sid']) or s['blb']!=previous['bl'])):
            return False
        if pos:
            counts=warm_free_counts(s,('dreams-of-macau','v2'))
            if not counts or (s['nst']==1)!=(pos==len(chain)-1):
                return False
            n,left,added=counts
            if pos==1:
                if s['st']!=4 or s['nst']!=21 or s['tw']!=0 or n!=left or n!=added or n<=0:
                    return False
            elif (s['st'] not in (21,22) or n!=last_n+added
                  or left!=last_left+added-int(s['st']==21)):
                return False
            free_win+=amount('tw')
            if Decimal(str(s['fs']['aw']))!=free_win or (s['nst']==1 and left!=0):
                return False
            last_n,last_left=n,left
        previous=s
    return True


def queen_waiting_choice(steps):
    """仅凭同一付费局连续回包确认待选择。不能当成已结清的初盘。"""
    if not steps or steps[-1]['nst']!=3:
        return False
    last=steps[-1]
    if (last.get('cbf') or {}).get('sc')!=3 or last['rl'].count(1)!=3:
        return False
    earned=0
    for i,x in enumerate(steps):
        earned+=x['tw']
        if (x['st']!=(4 if i else 1) or x['nst']!=(3 if i==len(steps)-1 else 4)
                or x.get('fs') is not None or x['tb']!=x.get('tbb')
                or (x['tb']!=0 if i else x['tb']<=0)
                or (x['cs'],x['ml'])!=(last['cs'],last['ml'])
                or abs(x['blb']-x['tb']-x['blab'])>.00001
                or abs(x['blab']+x['tw']-x['bl'])>.00001
                or abs(x['aw']-earned)>.00001):
            return False
    return True


def queen_closed_choice(steps, *, ongoing=False):
    """选择奖励不计作另一次付费旋转。只核实已完整记录的选择及免费局结清。"""
    picks=[i for i,s in enumerate(steps) if s['st']==3]
    if len(picks)!=1 or picks[0]==0 or (not ongoing and picks[0]==len(steps)-1):
        return False
    i=picks[0]
    fs=steps[i].get('fs') or {}
    total={0:20,1:10,2:5}.get(fs.get('ft'))
    choice=steps[i]
    trigger=steps[i-1]
    if fs.get('ft')==2 and (choice.get('cbf') or {}).get('m')==3:
        if (trigger.get('nst')!=3 or trigger.get('cbf')!=choice['cbf']
                or not choice.get('rl') or trigger.get('rl')!=choice['rl']):
            return False
    if not total or steps[i]['nst']!=21 or steps[i]['tw']!=0 or fs.get('s')!=total:
        return False
    remaining=total
    earned=0
    for index,s in enumerate(steps[i:]):
        current=s.get('fs') or {}
        if index and s['st'] not in (21,22):
            return False
        remaining-=int(s['st']==21)
        earned+=s['tw']
        if (s['tb']!=0 or current.get('ft')!=fs['ft'] or current.get('ts')!=total or
                current.get('as')!=0 or current.get('s')!=remaining or
                not math.isclose(current.get('aw',-1),earned,abs_tol=.00001,rel_tol=0) or
                not math.isclose(s['aw'],steps[i-1]['aw']+earned,abs_tol=.00001,rel_tol=0)):
            return False
    if ongoing:
        return remaining>=0 and steps[-1]['nst'] in (21,22) and (remaining>0 or steps[-1]['nst']==22)
    return remaining==0 and steps[-1]['nst']==1


def queen_choice_entry(chain, *, ongoing=False):
    """只核验重入时已选定的二十次免费局。选择响应缺失仍须单列。"""
    from decimal import Decimal
    picks=[i for i,x in enumerate(chain) if x['st']==3]
    if len(picks)!=1 or not queen_waiting_choice(chain[:picks[0]]) or not queen_closed_choice(chain,ongoing=ongoing):
        return False
    trigger,selected=chain[picks[0]-1:picks[0]+1]
    if (selected['fs']['ft']!=0 or selected['rl']!=trigger['rl']
            or selected.get('cbf')!=trigger.get('cbf') or not selected.get('cbf')):
        return False
    prev=None
    for x in chain:
        before,bet,debit,win,after,net=map(lambda k:Decimal(str(x[k])),('blb','tb','blab','tw','bl','np'))
        if (x['psid']!=chain[0]['sid'] or x['tbb']!=x['tb'] or win<0
                or before-bet!=debit or debit+win!=after or net!=win-bet
                or (x['cs'],x['ml'])!=(trigger['cs'],trigger['ml'])):
            return False
        if prev and (prev['nst']!=x['st'] or prev['bl']!=x['blb'] or int(prev['sid'])>=int(x['sid'])):
            return False
        if x['st'] in (21,22) and x['nst']!=(22 if win else 21 if x['fs']['s'] else 1):
            return False
        prev=x
    return True


def monkey_closed_free(chain, *, ongoing=False):
    """完整样本不允许跳步，包括没有收支变化的步骤。"""
    return _monkey_free_accounting(chain, ongoing=ongoing)


def _monkey_free_accounting(chain, *, ongoing=False, gap_after=None):
    """仅在线重入时可单独核对缺口两侧账目，不补造中间盘面。"""
    gap_seen=False
    from decimal import Decimal
    total=bonus=0
    left=None
    prev=None
    for x in chain:
        bet,win,before,debited,after,award,net=(Decimal(str(x[k])) for k in
                                               ('tb','tw','blb','blab','bl','aw','np'))
        total+=win
        if (win<0 or before-bet!=debited or debited+win!=after or award!=total
                or net!=win-bet or x['tbb']!=x['tb']):
            return False
        if prev is None:
            if x['st']!=1 or bet<=0 or x['sid']!=x['psid']:
                return False
        elif (bet or x['psid']!=prev['psid'] or int(x['sid'])<=int(prev['sid'])
              or prev['bl']!=x['blb'] or x['st']==1):
            return False
        elif x['st']!=prev['nst']:
            if (ongoing or gap_seen or prev['sid']!=gap_after or prev['st']!=22
                    or prev['nst']!=22 or prev['tw']<=0 or x['st']!=21 or not left):
                return False
            gap_seen=True
        fs=x.get('fs')
        if left is None:
            if x['st'] not in (1,4):
                return False
            if x['nst']==21:
                left=8
            elif x['nst']!=4 or fs:
                return False
        else:
            if x['st'] not in (21,22):
                return False
            left-=int(x['st']==21)
            bonus+=win
            if left<0 or x['nst']!=(22 if win else 21 if left else 1):
                return False
        if left is not None and (not isinstance(fs,dict) or set(fs)-{'ts','s','aw'}
                or fs.get('ts')!=8 or fs.get('s',0)!=left or Decimal(str(fs.get('aw',0)))!=bonus):
            return False
        prev=x
    if ongoing:
        return left is not None and prev['nst'] in (21,22)
    return left==0 and prev['nst']==1 and gap_seen==(gap_after is not None)


def check_round(folder, game_id, rows, entry, route, current_infos, codec=None, schema=None, *, read_body, terminal_receipt=None):
    origin, slug, version = route
    game = (slug, version)
    def document(row):
        return row['type']=='document' and row['method']=='GET' and _key(row['url'])==_key(entry['url'])
    def kind(row):
        match = GAME.fullmatch(urlsplit(row['url']).path)
        return match[3].lower() if row['method']=='POST' and match else ''
    def data(row):
        if kind(row) and codec:
            if row['mime'].split(';')[0].lower()!='application/octet-stream' or row['size']>16384:
                raise ValueError('传输与当前版本不符')
            return codec.response(read_body(folder,row),kind(row)=='gameinfo/get')
        return _envelope(dict(row, has_body=True, read=lambda: read_body(folder,row)))
    queen=game_id=='tes-84' and game==('queen-of-bounty','v2') and not codec
    def choice(row):
        return (queen and row['method']=='POST' and
                _key(row['url'])==(origin,'/game-api/queen-of-bounty/v2/Spin/Bonus'))
    spin_rows = [r for r in rows if kind(r)=='spin' or choice(r)]
    if not spin_rows or not current_infos:
        return None
    spin_route = _key(spin_rows[-1]['url'])
    if spin_route not in {(origin, f'/game-api/{slug}/{version}/{action}') for action in ('Spin', 'spin')}:
        return None
    if codec:
        scripts=[r for r in rows if schema and urlsplit(r['url']).path==schema['path'] and r['method']=='GET'
                 and r['status']==200 and r.get('size')]
        if not scripts or any(hashlib.sha256(read_body(folder,r)).hexdigest()!=schema['sha256'] for r in scripts):
            return None
    nav = spin_rows[-1].get('fp_rule_entry_row')
    old_entry = next((r for r in rows if r['id']==nav and document(r)),None)
    if not old_entry or hashlib.sha256(read_body(folder,old_entry)).hexdigest()!=entry['sha']:
        return None
    # 中间若重新经过另一入口版本，旧局不得用于当前导航。
    for r in rows:
        if r['id']>nav and document(r) and hashlib.sha256(read_body(folder,r)).hexdigest()!=entry['sha']:
            return None
    wanted = current_infos[-1]['ls']['si']
    open_free = wanted['nst']!=1
    hallow = game_id=='tes-35' and game==('mr-hallow-win','v2') and not codec
    clover = game_id=='tes-1601012' and game==('lucky-clover-riches','v2') and not codec
    irish = game_id=='tes-60' and game==('leprechaun-riches','v2') and not codec
    fixed_free=not codec and (game_id,game) in (
        ('tes-1635221',('zombie-outbreak','v2')),('tes-1572362',('gladiators-glory','v2')))
    other_json = not codec and (game_id,game) in (
        ('tes-119',('spirited-wonders','v2')), ('tes-1671262',('gemstones-gold','v2')),
        ('tes-120',('the-queens-banquet','v2')),
        ('tes-1623475',('anubis-wrath','v2')),('tes-79',('dreams-of-macau','v2')))
    # 丧尸危机仅允许在线核对重入，缺失的付费响应不能进入离线转换样本。
    outbreak_bridge=bool(terminal_receipt and not codec and game_id=='tes-1635221'
                         and game==('zombie-outbreak','v2'))
    paid_bridge=outbreak_bridge or not codec and (game_id,game) in (
        ('tes-79',('dreams-of-macau','v2')),('tes-83',('wild-fireworks','v2')))
    # 仅实时重入允许用同窗实收核对一次连消中间缺包，离线转换仍要求原件。
    cascade_bridge = bool(terminal_receipt and not codec and (game_id, game) in (
        ('tes-1529867', ('ninja-raccoon-frenzy', 'v2')),
        ('tes-120', ('the-queens-banquet', 'v2'))))
    json_free = (clover or irish or other_json or hallow or fixed_free) and open_free
    waiting_choice=queen and wanted['nst']==3 and wanted['st'] in (1,4)
    if (json_free or waiting_choice) and any(info['bl']!=wanted['bl'] for info in current_infos):
        return None
    rabbit=bool(codec and game_id=='tes-1543462' and game==('fortune-rabbit','v4') and open_free)
    showdown=bool(codec and game_id=='tes-135' and game==('wild-bounty-showdown','v4') and wanted.get('fs'))
    if showdown and any(info['bl']!=wanted['bl'] for info in current_infos):
        return None
    if rabbit and any(info['bl']!=wanted['bl'] for info in current_infos):
        return None
    if not waiting_choice and ((wanted['st']==1 or wanted['tb']!=0) and not (json_free or rabbit or showdown) or
            open_free and not ((codec or json_free) and warm_free_counts(wanted,game))):
        return None
    cfg = _config(current_infos[-1], game)
    if (any(_config(info,game)!=cfg for info in current_infos)
            or any(info['ls']['si']!=wanted for info in current_infos)):
        return None
    def valid_nav(number):
        prior=[r for r in rows if r.get('fp_rule_entry_row')==number]
        source=next((r for r in prior if r['id']==number and document(r)),None)
        if not source or hashlib.sha256(read_body(folder,source)).hexdigest()!=entry['sha']:
            return False
        auth=[r for r in prior if r['method']=='POST' and urlsplit(r['url']).path in VERIFY
              and _key(r['url'])[0]==origin and r.get('status')==200]
        for row in auth:
            _session(data(row),int(game_id.removeprefix('tes-')),slug,'')
        infos=[r for r in prior if kind(r)=='gameinfo/get']
        return bool(auth and infos and all(_key(r['url'])==(origin,f'/game-api/{slug}/{version}/GameInfo/Get')
                                           and _config(data(r),game)==cfg for r in infos))
    # 只核对下一次入场的起始盘面。缺失的 Spin 仍在原始记录中保留缺口，
    # 不把 GameInfo 写为 Spin，也不将该旧局加入转换样本。
    macau_live=bool(terminal_receipt and game_id=='tes-79' and game==('dreams-of-macau','v2') and not codec)
    monkey_live=bool(terminal_receipt and codec and game_id=='tes-2090174'
                     and game==('monkeys-wild-party','v4') and schema
                     and schema['sha256']=='898aa4c85788fe353a72e155784773502a977216b97c3fcb7e839a95197ddaff')
    monkey_break=None
    outbreak_middle=False
    free_gaps=set()
    restored = {}
    unchanged_request=None
    # 百鬼夜行原窗有一次连消请求未收到响应。仅当重入仍是上一盘、下一步已结清，
    # 且整局实收逐笔吻合时，才允许识别末盘。未回请求仍保留在原件缺口中。
    if (terminal_receipt and not codec and game_id=='tes-119' and game==('spirited-wonders','v2')
            and not open_free and wanted['st']==4 and not wanted.get('fs') and len(spin_rows)>=4):
        prev,missing_row,final=spin_rows[-3:]
        if missing_row.get('state')=='pending' and not missing_row.get('body'):
            bridges=[x for x in rows if prev['id']<x['id']<final['id'] and kind(x)=='gameinfo/get']
            if (len(bridges)!=1 or not missing_row['id']<nav<bridges[0]['id']<final['id']
                    or bridges[0].get('fp_rule_entry_row')!=nav or _key(missing_row['url'])!=spin_route
                    or missing_row.get('fp_rule_entry_row')!=prev.get('fp_rule_entry_row')
                    or any(x['bl']!=wanted['bl'] for x in current_infos)):
                return None
            prior=data(prev)['si']
            snapshot=data(bridges[0])
            if (prior['st']!=4 or prior['nst']!=4 or snapshot['ls']['si']!=prior
                    or snapshot['bl']!=prior['bl'] or wanted['tw']!=0):
                return None
            for mid in rows:
                if mid['id']>final['id'] and kind(mid)=='gameinfo/get':
                    if (not valid_nav(mid.get('fp_rule_entry_row')) or data(mid)['ls']['si']!=wanted
                            or data(mid)['bl']!=wanted['bl']):
                        return None
            unchanged_request=dict(spin=missing_row['id'],unchanged_game_info=bridges[0]['id'])
            spin_rows=spin_rows[:-2]+[final]
    def observed_step(row):
        if row['id'] in restored:
            return restored[row['id']][1]
        return data(row)['si']

    # 从最后一笔倒推到付费起点。
    chain, seen, checked = [], {}, set()
    missing_last=None
    last=spin_rows[-1]
    # 仅实时重入可核对一次无收支的免费步。保留缺包标记，不能作为录制样本。
    if showdown and terminal_receipt and open_free and last.get('state')=='pending' and not last.get('body'):
        if (len(spin_rows)<2 or wanted['st']!=21 or wanted['nst']!=21 or wanted['tw']
                or any(kind(x)=='gameinfo/get' and x['id']>last['id'] for x in rows)):
            return None
        _spin(wanted,game=game)
        chain.append(wanted)
        seen[wanted['sid']]=wanted
        missing_last=last['id']
        spin_rows=spin_rows[:-1]
    if game==('monkeys-wild-party','v4') and open_free:
        # 中途重入只追踪原奖励。缺失的最后一步必须由同窗重入盘及截至该步的钱包共同证明。
        if (not monkey_live or wanted['st']!=22 or wanted['nst']!=22 or wanted['tw']<=0
                or last.get('state')!='unavailable' or last.get('status')!=200 or last.get('size')!=0
                or last.get('body') or _key(last['url'])!=spin_route or len(spin_rows)<2
                or spin_rows[-2].get('fp_rule_entry_row')!=nav
                or any(info['bl']!=wanted['bl'] for info in current_infos)
                or any(kind(x)=='gameinfo/get' and x['id']>last['id'] for x in rows)):
            return None
        _spin(wanted,game=game)
        chain.append(wanted)
        seen[wanted['sid']]=wanted
        missing_last=last['id']
        spin_rows=spin_rows[:-1]
    if (terminal_receipt and hallow and open_free and wanted['st']==3 and len(spin_rows)>=2
            and last.get('state') in ('pending','failed','unavailable') and not last.get('body')):
        if last.get('fp_rule_entry_row')!=nav or _key(last['url'])!=spin_route:
            return None
        _spin(wanted,game=game)
        chain.append(wanted)
        seen[wanted['sid']]=wanted
        missing_last=last['id']
        spin_rows=spin_rows[:-1]
    if (terminal_receipt and codec and game_id=='tes-2075272' and game==('zombie-blasters','v4')
            and last.get('state') in ('pending','failed','unavailable') and not last.get('body')):
        # 仅核实本窗旧局是否已结清。缺失响应单列，不加入 Spin 样本或补记次数。
        if (len(spin_rows)<3 or wanted['st']!=4 or wanted['nst']!=1 or wanted['tb']!=0
                or any(info['bl']!=wanted['bl'] for info in current_infos)):
            return None
        _spin(wanted,game=game)
        chain.append(wanted)
        seen[wanted['sid']]=wanted
        missing_last=last['id']
        spin_rows=spin_rows[:-1]
    for r in reversed(spin_rows):
        source_nav=r.get('fp_rule_entry_row')
        if (source_nav!=nav and not codec and open_free and not json_free or (not choice(r) and _key(r['url'])!=spin_route)):
            return None
        if source_nav not in checked:
            if not valid_nav(source_nav):
                return None
            checked.add(source_nav)
        monkey_gap=(monkey_live and r.get('state')=='unavailable' and r.get('status')==200
                    and r.get('size')==0)
        # 仅本窗重入允许用下一次 GameInfo 核对选择结果，不写入或替换原 Spin。
        queen_gap=bool(queen and terminal_receipt and choice(r) and not r.get('size'))
        showdown_gap=bool(showdown and terminal_receipt and r.get('state')=='pending')
        missing=((clover or hallow or paid_bridge or cascade_bridge or queen_gap or showdown_gap) and r.get('state') in ('pending','failed'))
        if ((missing or monkey_gap) and not open_free and chain and (not restored or free_gaps and len(restored)<2)
                and source_nav!=nav and not r.get('body')):
            # 仅接受一次跨导航失去响应的步骤。后一次入场必须在下一步之前
            # 返回原盘，且前后完整回包必须能按同一局号、余次和金额连续对上。
            following=next(x for x in spin_rows if x['id']>r['id'])
            next_nav=following.get('fp_rule_entry_row')
            if not next_nav or not r['id']<next_nav<following['id']:
                return None
            bridges=[x for x in rows if x.get('fp_rule_entry_row')==next_nav and
                     next_nav<x['id']<following['id'] and kind(x)=='gameinfo/get']
            if len(bridges)!=1 or current_infos[-1]['bl']!=wanted['bl']:
                return None
            opening=data(bridges[0])
            si=opening['ls']['si']
            if macau_live and si['st'] in (21,22):
                if (si['tw']!=0 or si['tb']!=0 or opening['bl']!=si['bl']
                        or any(x['bl']!=wanted['bl'] for x in current_infos)
                        or [x['id'] for x in rows if r['id']<x['id']<following['id']
                            and kind(x)=='gameinfo/get']!=[bridges[0]['id']]):
                    return None
                free_gaps.add(r['id'])
            elif free_gaps:
                return None
            if opening['bl']!=si['bl'] or not paid_bridge and si['tb']!=0:
                return None
            if showdown_gap:
                if (si['st']!=21 or si['nst']!=21 or si['tw'] or not warm_free_counts(si,game)
                        or [x['id'] for x in rows if r['id']<x['id']<following['id']
                            and kind(x)=='gameinfo/get']!=[bridges[0]['id']]):
                    return None
            elif queen_gap:
                if (si['st']!=3 or si['nst']!=21 or any(x['bl']!=wanted['bl'] for x in current_infos)
                        or [x['id'] for x in rows if r['id']<x['id']<following['id']
                            and kind(x)=='gameinfo/get']!=[bridges[0]['id']]):
                    return None
            elif free_gaps:
                if not warm_free_counts(si,game):return None
            elif paid_bridge:
                # 仅用于恢复入场。未收到的付费响应保留缺口，严禁补造原包或追加计数。
                older=[x for x in spin_rows if x['id']<r['id']]
                if not older:
                    return None
                prev=data(older[-1])['si']
                # 丧尸危机还可能只丢失连消中间一步。重入快照只供原窗对账，
                # 必须夹在同一母局的两个实录步骤之间，并由下方整局钱包逐笔证明。
                outbreak_middle=outbreak_bridge and si['st']==4
                if outbreak_middle:
                    if (si['nst']!=4 or si['tb']!=0 or si['tw']<=0 or si.get('fs')
                            or prev['nst']!=4 or prev['psid']!=si['psid'] or prev['bl']!=si['blb']
                            or older[-1].get('fp_rule_entry_row')!=source_nav
                            or _key(older[-1]['url'])!=spin_route
                            or any(x['bl']!=wanted['bl'] for x in current_infos)
                            or [x['id'] for x in rows if older[-1]['id']<x['id']<following['id']
                                and kind(x)=='gameinfo/get']!=[bridges[0]['id']]):
                        return None
                else:
                    if outbreak_bridge:
                        # 漏包前可能刚重入。该次入场必须与前一笔已结束的原盘逐字段相同。
                        old_nav=older[-1].get('fp_rule_entry_row')
                        if (_key(older[-1]['url'])!=spin_route or not old_nav or not valid_nav(old_nav)
                                or not older[-1]['id']<source_nav<r['id']):
                            return None
                        prior=[x for x in rows if older[-1]['id']<x['id']<r['id'] and kind(x)=='gameinfo/get']
                        if not prior or any(not valid_nav(x.get('fp_rule_entry_row')) or data(x)['ls']['si']!=prev
                                            or data(x)['bl']!=prev['bl'] for x in prior):
                            return None
                    elif older[-1].get('fp_rule_entry_row')!=source_nav:
                        return None
                    if (prev['nst']!=1 or prev['bl']!=si['blb'] or prev['psid']==si['psid']
                            or any(x['bl']!=wanted['bl'] for x in current_infos)):
                        return None
                for mid in {x.get('fp_rule_entry_row') for x in rows if r['id']<x['id']<following['id']
                            and kind(x)=='gameinfo/get'}:
                    if not mid or not valid_nav(mid):
                        return None
                    for x in rows:
                        if x.get('fp_rule_entry_row')==mid and kind(x)=='gameinfo/get':
                            check=data(x)
                            if check['ls']['si']!=si or check['bl']!=si['bl']:
                                return None
            elif monkey_gap:
                # 仅恢复同窗入场。重入盘必须在两条实录之间，且整局另有逐笔钱包证明。
                older=[x for x in spin_rows if x['id']<r['id']]
                if (not older or older[-1].get('fp_rule_entry_row')!=source_nav
                        or si['st']!=22 or si['nst']!=22 or si['tw']<=0
                        or any(info['bl']!=wanted['bl'] for info in current_infos)
                        or [x['id'] for x in rows if older[-1]['id']<x['id']<following['id']
                            and kind(x)=='gameinfo/get']!=[bridges[0]['id']]):
                    return None
            elif cascade_bridge:
                if (si['st']!=4 or si['nst']!=4 or si['tw']<=0 or si.get('fs')
                        or any(info['bl']!=wanted['bl'] for info in current_infos)
                        or [x['id'] for x in rows if r['id']<x['id']<following['id']
                            and kind(x)=='gameinfo/get']!=[bridges[0]['id']]):
                    return None
            elif hallow:
                if si['st']!=3 or any(x['bl']!=wanted['bl'] for x in current_infos):
                    return None
            elif si['st'] not in (21,22) or not warm_free_counts(si,game):
                return None
            restored[r['id']]=(bridges[0]['id'],si)
        else:
            si = data(r)['si']
        _spin(si,game=game)
        if queen and choice(r)!=(si['st']==3):
            return None
        # 这些游戏可以在普通连消最后一步触发免费局。
        before_free = (json_free and si['st'] in (1,4) and si['nst']==4
                       and not si.get('fs') and si.get('tbb')==si['tb']
                       and (si['tb']>0 if si['st']==1 else si['tb']==0))
        if json_free and not before_free and not warm_free_counts(si,game):
            return None
        if not chain and si!=wanted:
            return None
        if not si['sid'] or not si['psid'] or si['psid']!=wanted['psid']:
            return None
        if si['sid'] in seen:
            if si!=seen[si['sid']]:
                return None
            continue
        if chain and not math.isclose(si['bl'],chain[-1]['blb'],abs_tol=0.00001,rel_tol=0):
            return None
        if chain and si['nst']!=chain[-1]['st']:
            # 同版、同导航、已回普通局才允许继续核账。缺口仍阻止原局用于转换。
            if (not monkey_live or open_free or monkey_break or restored or si['st']!=22
                    or si['nst']!=22 or chain[-1]['st']!=21):
                return None
            monkey_break=(r['id'],si['sid'],chain[-1]['sid'])
        if rabbit:
            counts=rabbit_counts(si)
            if not counts or (chain and (counts[1]!=rabbit_counts(chain[-1])[1]+1
                    or int(si['sid'])>=int(chain[-1]['sid'])
                    or abs(si['aw']+chain[-1]['tw']-chain[-1]['aw'])>.00001)):
                return None
        if fixed_free and json_free:
            if (not math.isclose(si['blb']-si['tb'],si['blab'],abs_tol=.00001,rel_tol=0)
                    or not math.isclose(si['blab']+si['tw'],si['bl'],abs_tol=.00001,rel_tol=0)
                    or si['st']==1 and not math.isclose(si['aw'],si['tw'],abs_tol=.00001,rel_tol=0)
                    or chain and not math.isclose(si['aw']+chain[-1]['tw'],chain[-1]['aw'],abs_tol=.00001,rel_tol=0)):
                return None
        if json_free and not hallow and chain and not before_free:
            later=chain[-1]
            if game in (('spirited-wonders','v2'),('gemstones-gold','v2')) and not math.isclose(
                    si['aw']+later['tw'],later['aw'],abs_tol=.00001,rel_tol=0):
                return None
            total,left,_=warm_free_counts(si,game)
            new_total,new_left,added=warm_free_counts(later,game)
            if (new_total!=total+added or new_left!=left+added-int(later['st']==21) or
                    not math.isclose(si['fs']['aw']+later['tw'],later['fs']['aw'],abs_tol=.00001,rel_tol=0)):
                return None
        if (si['cs'],si['ml'])!=(wanted['cs'],wanted['ml']):
            return None
        seen[si['sid']] = si
        chain.append(si)
        if si['st']==1:
            if si['sid']!=si['psid'] or si['tb']<=0 or (len(chain)<2 and not (json_free or waiting_choice or rabbit or showdown)):
                return None
            if showdown:
                ordered=chain[::-1]
                previous=None
                total_win=0
                for step in ordered:
                    total_win+=step['tw']
                    if not math.isclose(step['aw'],total_win,abs_tol=.00001,rel_tol=0):
                        return None
                    if not step.get('fs'):
                        if previous or step['st'] not in (1,4) or step['nst']!=4:
                            return None
                        continue
                    counts=warm_free_counts(step,game)
                    if not counts:
                        return None
                    if previous is None:
                        if step['st'] not in (1,4):
                            return None
                    elif (int(step['sid'])<=int(previous['sid'])
                          or counts[1]!=previous['fs'].get('s',0)-int(step['st']==21)
                          or not math.isclose(step['fs'].get('aw',0),previous['fs'].get('aw',0)+step['tw'],
                                              abs_tol=.00001,rel_tol=0)):
                        return None
                    previous=step
                if not previous or (terminal_receipt and not terminal_receipt(ordered)):
                    return None
            # JSON 暖启动也可能在同一奖励局中跨导航。每次重入必须返回上一次观测的同一盘面。
            if (not codec or rabbit or showdown or monkey_live and restored) and source_nav!=nav:
                for prior_nav,next_nav in zip(sorted(checked),sorted(checked)[1:]):
                    previous = next(x for x in reversed(spin_rows)
                                    if x.get('fp_rule_entry_row')==prior_nav and x['id']>=r['id'])
                    next_spin = next(x for x in spin_rows if x.get('fp_rule_entry_row')==next_nav)
                    bridge = [x for x in rows if x.get('fp_rule_entry_row')==next_nav and
                              next_nav < x['id'] < next_spin['id'] and kind(x)=='gameinfo/get']
                    if not bridge or any(data(x)['ls']['si']!=observed_step(previous) or
                                         data(x)['bl']!=observed_step(previous)['bl'] for x in bridge):
                        return None
            if waiting_choice and not queen_waiting_choice(chain[::-1]):
                return None
            if queen and any(step['st']==3 for step in chain) and not queen_closed_choice(chain[::-1]):
                return None
            if hallow and open_free and not hallow_closed_bonus(chain[::-1],ongoing=True):
                return None
            if restored and hallow:
                if not hallow_closed_bonus(chain[::-1]):
                    return None
            elif free_gaps:
                if (set(restored)!=free_gaps or any(v[1] not in chain[1:-1] for v in restored.values())
                        or not macau_complete_free(chain[::-1]) or not terminal_receipt(chain[::-1])):
                    return None
            elif restored and queen:
                ordered=chain[::-1]
                if (len(restored)!=1 or not queen_choice_entry(ordered)
                        or not terminal_receipt(ordered)):
                    return None
                for mid in rows:
                    if mid['id']>spin_rows[-1]['id'] and kind(mid)=='gameinfo/get':
                        if (not valid_nav(mid.get('fp_rule_entry_row')) or data(mid)['ls']['si']!=wanted
                                or data(mid)['bl']!=wanted['bl']):
                            return None
            elif restored and showdown:
                # 已核对同窗实收。只允许一次中间缺包，之后的每次重入必须仍是同一末盘。
                if not terminal_receipt or len(restored)!=1 or next(iter(restored.values()))[1] not in chain[1:-1]:
                    return None
                for mid in rows:
                    if mid['id']>spin_rows[-1]['id'] and kind(mid)=='gameinfo/get':
                        if (not valid_nav(mid.get('fp_rule_entry_row')) or data(mid)['ls']['si']!=wanted
                                or data(mid)['bl']!=wanted['bl']):
                            return None
            elif restored and monkey_live:
                ordered=chain[::-1]
                if (len(restored)!=1 or next(iter(restored.values()))[1] not in ordered[1:-1]
                        or not monkey_closed_free(ordered)):
                    return None
                for mid in rows:
                    if mid['id']>spin_rows[-1]['id'] and kind(mid)=='gameinfo/get':
                        if (not valid_nav(mid.get('fp_rule_entry_row')) or data(mid)['ls']['si']!=wanted
                                or data(mid)['bl']!=wanted['bl']):
                            return None
                if not terminal_receipt(ordered):
                    return None
            elif restored and cascade_bridge:
                if game_id == 'tes-120':
                    # 同一末盘可多次重入。中间任一导航的配置、盘面或余额不同都拒绝。
                    for mid in rows:
                        if mid['id'] > spin_rows[-1]['id'] and kind(mid) == 'gameinfo/get':
                            if (not valid_nav(mid.get('fp_rule_entry_row')) or data(mid)['ls']['si'] != wanted
                                    or data(mid)['bl'] != wanted['bl']):
                                return None
                if (len(restored)!=1 or next(iter(restored.values()))[1] not in chain[1:-1]
                        or any(int(a['sid'])<=int(b['sid']) for a,b in zip(chain,chain[1:]))
                        or not terminal_receipt(chain[::-1])):
                    return None
            elif restored and paid_bridge:
                ordered=chain[::-1]
                if outbreak_bridge:
                    for middle in rows:
                        if middle['id']>spin_rows[-1]['id'] and kind(middle)=='gameinfo/get':
                            if (not valid_nav(middle.get('fp_rule_entry_row')) or data(middle)['ls']['si']!=wanted
                                    or data(middle)['bl']!=wanted['bl']):
                                return None
                if outbreak_bridge:
                    if len(restored)!=1:
                        return None
                    if outbreak_middle:
                        if next(iter(restored.values()))[1] not in ordered[1:-1]:
                            return None
                    elif r['id'] not in restored:
                        return None
                    if (any(int(a['sid'])>=int(b['sid']) for a,b in zip(ordered,ordered[1:]))
                            or any(step['np']!=round(step['tw']-step['tb'],4) for step in ordered)
                            or not terminal_receipt(ordered)):
                        return None
                total=0
                for pos,step in enumerate(ordered):
                    total+=step['tw']
                    if (step['st']!=(4 if pos else 1) or step['nst']!=(4 if pos+1<len(ordered) else 1)
                            or step.get('fs') or step['tb']!=(0 if pos else si['tb']) or step['tb']!=step.get('tbb')
                            or not math.isclose(step['blb']-step['tb'],step['blab'],abs_tol=.00001,rel_tol=0)
                            or not math.isclose(step['blab']+step['tw'],step['bl'],abs_tol=.00001,rel_tol=0)
                            or not math.isclose(total,step['aw'],abs_tol=.00001,rel_tol=0)):
                        return None
            elif restored:
                ordered=chain[::-1]
                for index,step in enumerate(ordered):
                    counts=warm_free_counts(step,game)
                    if (not counts or not math.isclose(step['blb']-step['tb'],step['blab'],abs_tol=.00001,rel_tol=0)
                            or not math.isclose(step['blab']+step['tw'],step['bl'],abs_tol=.00001,rel_tol=0)):
                        return None
                    if index:
                        prev=ordered[index-1]
                        total,left,_=warm_free_counts(prev,game)
                        new_total,new_left,added=counts
                        if (int(step['sid'])<=int(prev['sid']) or new_total!=total+added
                                or new_left!=left+added-int(step['st']==21)
                                or not math.isclose(prev['fs']['aw']+step['tw'],step['fs']['aw'],abs_tol=.00001,rel_tol=0)):
                            return None
            terminal={}
            if unchanged_request:
                ordered=chain[::-1]
                if len(ordered)<3 or restored or any(int(a['sid'])>=int(b['sid']) for a,b in zip(ordered,ordered[1:])):
                    return None
                total=0
                for i,step in enumerate(ordered):
                    total+=step['tw']
                    if (step['st']!=(4 if i else 1) or step['nst']!=(1 if i==len(ordered)-1 else 4)
                            or step.get('fs') or step['tb']!=step['tbb']
                            or not math.isclose(step['aw'],total,abs_tol=.00001,rel_tol=0)):
                        return None
                witness=terminal_receipt(ordered)
                if not witness:
                    return None
                terminal=dict(entry_only_gaps=[dict(**unchanged_request,**witness)])
            if monkey_break:
                row_id,prior_sid,next_sid=monkey_break
                ordered=chain[::-1]
                if (restored or missing_last is not None or checked!={nav}
                        or any(info['bl']!=wanted['bl'] for info in current_infos)
                        or not _monkey_free_accounting(ordered,gap_after=prior_sid)):
                    return None
                for mid in rows:
                    if mid['id']>spin_rows[-1]['id'] and kind(mid)=='gameinfo/get':
                        info=data(mid)
                        if (not valid_nav(mid.get('fp_rule_entry_row')) or info['ls']['si']!=wanted
                                or info['bl']!=wanted['bl']):
                            return None
                witness=terminal_receipt(ordered)
                if not witness:
                    return None
                terminal=dict(entry_only_gaps=[dict(after_spin=row_id,after_sid=prior_sid,
                              before_sid=next_sid,reason='免费连消状态不连续，仅核验重入余额',**witness)])
            if missing_last is not None:
                if checked!={nav} or restored:
                    return None
                if monkey_live and not monkey_closed_free(chain[::-1],ongoing=True):
                    return None
                witness=terminal_receipt(chain[::-1])
                if not witness:
                    return None
                terminal=dict(entry_only_gaps=[dict(spin=missing_last,**witness)])
            return dict(source_entry_row=source_nav,source_paid_row=r['id'],source_last_spin_row=spin_rows[-1]['id'],**terminal,
                        **({'entry_only_gaps':[{'spin':i,'game_info':v[0]} for i,v in restored.items()]} if restored else {}),
                        **({'waiting_choice':True} if waiting_choice else {}),
                        open_free=open_free,steps=len(chain),source_sha256=hashlib.sha256(read_body(folder,spin_rows[-1])).hexdigest())
        if si['tb']!=0:
            return None
    return None
