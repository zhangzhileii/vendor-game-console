"""从单款 FP 累计清单选择启动资料及可核实的同版补抓。原始归档保持完整。"""
import json
import re
from collections import Counter, defaultdict
from pg_player_selection import capture_path
from pathlib import PurePosixPath
from urllib.parse import parse_qs, urlsplit

from captured_client import ASSETS, PRIVATE_ROUTE, _key
from ways_engine import CaptureGap


def static_key(row):
    if row.get("method") != "GET":
        return None
    key = _key(row.get("url") or "")
    if not key or PRIVATE_ROUTE.search(key[1]) or re.search(r"/(?:game-api|web-api|wallet-api|merchant-api)/", key[1], re.I):
        return None
    ext = PurePosixPath(key[1]).suffix.lower()
    if ext in ASSETS or ext in (".html", ".htm") or (row.get("type") or row.get("resource_type")) in (
            "document", "stylesheet", "script", "image", "media", "font"):
        return key
    return None


def external_tag_manager(key, entry_key):
    # 该外部统计脚本能独立于同款客户端变更。同次窗口原件仍保留。
    return bool(entry_key and key == ("https://www.googletagmanager.com","/gtm.js") and key[0]!=entry_key[0])


def digest(row):
    # select_rows 已按清单核验了所有正文引用；这里只筛选能用于启动和补抓的响应。
    if (row.get("status") == 200 and row.get("state") == "complete" and
            type(row.get("size")) is int and row["size"] > 0):
        return row.get("sha256")
    return None


def same_version(entry, assets, other_entry, other_assets):
    shared = other_assets.keys() & assets.keys()
    common_loader = any(PurePosixPath(k[1]).suffix.lower() in (".js", ".mjs", ".wasm", ".css", ".json")
                        for k in shared)
    return entry == other_entry and common_loader and all(other_assets[k] == assets[k] for k in shared)


def matches_primary(load,anchor,primary_entry,primary_assets,allowed):
    _,entry,_,assets,*_=anchor
    if same_version(primary_entry,primary_assets,load[1],load[3]):
        return True
    # 这些游戏缓存导航有时只重取 shared 脚本。用同族完整启动作交叉核验。
    # 两侧都须有共同加载器，入口三方一致，任意两份共有资源均不能冲突。
    path=primary_entry[0][1]
    if (path not in ('/35/index.html','/60/index.html','/79/index.html','/83/index.html','/1601012/index.html') or anchor[0] not in allowed
            or primary_entry!=entry or load[1]!=entry):
        return False
    main={k for k in primary_assets if k[1].startswith(path.rsplit('/',1)[0]+'/assets/main/index.') and k[1].endswith('.js')}
    return (len(main)==1 and main.issubset(assets)
            and all(len(primary_assets[k])==1 for k in main)
            and same_version(primary_entry,primary_assets,entry,assets)
            and same_version(entry,assets,load[1],load[3])
            and all(primary_assets[k]==load[3][k] for k in primary_assets.keys() & load[3].keys()))


def add_menu_rule(selected, loads, anchor, chosen, archive, root):
    """回合与打开菜单可能在不同窗口。只补同版、同 API 来源、同游戏的公开规则回包。"""
    from offline_samples import GAME, MAX_JSON, PROXY, _public
    from reader import _body_path, _disk_body

    endpoint = PROXY + 'v2/GameRule/Get'
    origins = {key[0] for r in chosen[2] if r.get('method') == 'POST' and digest(r)
               and (key := _key(r['url'])) and GAME.fullmatch(key[1]) and key[1].endswith('/GameInfo/Get')}
    entry, assets = anchor[1], anchor[3]
    game_id = entry[0][1].split('/')[1]
    rule_keys = {(origin, endpoint) for origin in origins}
    def is_rule(row):
        return row.get('method') == 'POST' and endpoint in row['url'] and _key(row['url']) in rule_keys

    def public_value(row):
        if not digest(row) or row['size'] > MAX_JSON or row.get('mime','').split(';')[0].strip().lower() != 'application/json':
            return None
        data = json.loads(_disk_body(_body_path(root, row['body']), row['size'], row['sha256']))
        if not isinstance(data, dict) or data.get('err', True) is not None:
            return None
        rule = _public('v2/GameRule/Get', data.get('dt'), int(game_id))
        return json.dumps(rule, sort_keys=True, allow_nan=False) if rule else None

    def language(load):
        page = next((r for r in load[2] if static_key(r) == entry[0] and digest(r) == entry[1]), {})
        query = parse_qs(urlsplit(page.get('url','')).query)
        return [query.get(k) for k in ('l','lang','locale','language')]

    def bound_to_game(row):
        sha = row.get('fp_request_body_sha256')
        size = archive.get('objects', {}).get(sha)
        if not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}',sha) or type(size) is not int or not 0 < size <= 8192:
            return False
        ext = archive.get('object_extensions', {}).get(sha, '.bin')
        data = _disk_body(_body_path(root, 'bodies/' + sha + ext), size, sha)
        form = parse_qs(data.decode('ascii'), keep_blank_values=True)
        ids = form.get('gi',[]) + form.get('gid',[])
        return bool(ids) and all(i == game_id for i in ids)

    current = [r for r in selected if is_rule(r)]
    def eligible_rules(rows, navigation, supplement):
        entries = {r.get('fp_row_id') for r in navigation[2] if static_key(r) == entry[0] and digest(r) == entry[1]}
        for row in rows:
            if is_rule(row) and (row.get('fp_rule_entry_row') is None or row['fp_rule_entry_row'] in entries):
                try:
                    check_gid = supplement or row.get('fp_request_body_sha256') in archive.get('objects', {})
                    if (not check_gid or bound_to_game(row)) and (value := public_value(row)):
                        yield value, row
                except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                    continue
    candidates = dict(eligible_rules(current, chosen, False))
    if not candidates:
        lang = language(anchor)
        for other in loads:
            if other is not chosen and same_version(entry,assets,other[1],other[3]) and language(other) == lang:
                candidates.update(eligible_rules(other[2], other, True))
    if len(candidates) > 1:
        raise CaptureGap('同版游戏的 GameRule/Get 返回多套规则，请在同一次游戏导航内打开玩法规则并保存。')
    if candidates:
        row = next(iter(candidates.values()))
        return [r for r in selected if not is_rule(r)] + [row], row['fp_batch_id']
    return [r for r in selected if not is_rule(r)], None


def unfinished_tail(records, source_rows, audit, summary):
    """仅接受连续完整付费局之后唯一的未结尾局，返回应隔离的 Spin 在输入中的序号。"""
    from offline_samples import _envelope

    rounds = audit['rounds']
    if (len(rounds) < 9 or audit['closed_rounds'] != len(rounds)-1
            or any(not r['closed'] for r in rounds[:-1]) or rounds[-1]['closed']):
        return ()
    tail = rounds[-1]['steps']
    positions = [s['input_row'] for s in tail]
    gap = '未完整记录的局链'
    if audit['counts']:
        # 导航中断时，录制器会在最后一条已收回包之后登记仍无任何响应的 Spin。
        # 仅允许该末笔明确的未完成请求；服务拒绝、丢失正文或中间断点均整段保留待查。
        last = positions[-1]
        route = _key(records[last-1]['url'])
        pending = [(n,r) for n,r in enumerate(source_rows[last:],last+1)
                   if r['method']=='POST' and _key(r['url'])==route]
        if audit['counts'] != {'rejected':1} or len(pending) != 1:
            return ()
        n,row = pending[0]
        if (row.get('state')!='unavailable' or row.get('status') is not None or row.get('size')!=0
                or row.get('body') or row.get('error')!='停止时请求未完成，未能取得完整响应。'):
            return ()
        positions.append(n)
        gap = '无法匹配的旋转或连续局步骤'
    if (tail[0]['state'] != 1 or tail[-1]['next'] == 1
            or audit['unique_steps']-len(tail) != summary.get('round_steps',summary['spin_responses'])
            or summary['gaps'].get(gap) != 1
            or summary['observed_spin_responses'] != summary['spin_responses']+len(positions)):
        return ()
    # 闭局状态与父局号已由 captured_rounds 核对；额外检查跨步余额和同局下注档位。
    previous_balance = None
    previous_row = 0
    for r in rounds:
        opening_bet = None
        for step in r['steps']:
            number = step['input_row']
            si = _envelope(records[number-1])['si']
            bet = (si['cs'],si['ml'])
            if (not step['wallet_matches'] or number <= previous_row
                    or previous_balance is not None and abs(previous_balance-si['blb']) > .00001
                    or opening_bet is not None and bet != opening_bet):
                return ()
            previous_row, previous_balance, opening_bet = number, si['bl'], bet
    return positions


def independent_loads(candidates, anchor, primary_entry, primary_assets, original, allowed):
    # 最近一次启动也可能命中缓存。只让同一前窗较早的完整启动证明该窗后续导航的版本。
    by_session=defaultdict(list)
    for load in candidates:
        if load[0]!=original and load[0] in allowed:
            by_session[load[0]].append(load)
    for load in candidates:
        if load[0]==original or load[0] not in allowed:
            continue
        if matches_primary(load,anchor,primary_entry,primary_assets,allowed):
            yield load
            continue
        row=load[2][0].get('fp_row_id')
        if type(row)!=int:
            continue
        for prior in by_session[load[0]]:
            start=prior[2][0].get('fp_row_id')
            if type(start)==int and start<row and matches_primary(load,prior,primary_entry,primary_assets,allowed):
                yield load
                break


def sample_session(loads, anchor, static_rows, target, root, independent_of=None, warm_context=None):
    """只在已证同版的独立导航间比较真实回合。认证、GameInfo 与 Spin 必须全部来自选中的一个导航。"""
    from captured_client import _candidates, _scope
    from compile_engine import captured_steps, required_branch_gaps, training_boundary
    from capture_round_audit import captured_rounds
    from original_payout_audit import GAMES, missing_original_features
    from offline_samples import GAME, VERIFY, build_samples
    from reader import _body_key, _entry_row

    _, entry, _, assets, *_ = anchor
    available=defaultdict(set)
    for row in static_rows:
        if (key:=static_key(row)) and (sha:=digest(row)):
            available[key].add(sha)
    eligible = [load for load in loads if load is not anchor
                and same_version(entry, assets, load[1], load[3])
                and all(len(versions)==1 and available.get(key)==versions for key,versions in load[3].items())
                and any(r['method']=='POST' and urlsplit(r['url']).path.lower().endswith('/spin')
                        and digest(r) for r in load[2])]
    if target.get('brand') != 'PG':
        return anchor, None, []
    request_files = {_body_key(r['request_body']) for load in loads for r in load[2] if isinstance(r.get('request_body'),str)}
    issues = Counter()
    groups = defaultdict(list)
    originals = {}
    for row in static_rows:
        key = static_key(row)
        if key and digest(row):
            wrapped = _entry_row(row,False,root,issues,request_files)
            groups[key].append(wrapped)
            originals[id(wrapped)] = row
    found,pages = _candidates(groups)
    chosen = entry[0]
    if chosen not in found:
        return anchor,None,[]
    main = re.compile(re.escape(chosen[1].rsplit('/',1)[0])+r'/assets/main/index(?:[.-][\w-]+)?\.js')
    sources = []
    for key,items in _scope(chosen,found[chosen][0],found,pages,groups):
        if main.fullmatch(key[1]):
            for item in items:
                if item['has_body'] and 0<item['size']<=8*1024*1024:
                    item['read']()  # 静态字段解析前校验实际文件边界、大小及摘要。
                    row=originals[id(item)]
                    sources.append(dict(path=key[1],file=row['body'],output_bytes=row['size'],source_sha256=row['sha256']))
    manifest = dict(entry=dict(path=chosen[1]),assets=sources)

    tails = {}
    def score(load):
        records, source_rows = [], []
        for row in load[2]:
            path=urlsplit(row['url']).path
            if row['method']=='POST' and (GAME.fullmatch(capture_path(path)) or path in VERIFY):
                records.append(_entry_row(row,False,root,issues,request_files))
                source_rows.append(row)
        try:
            bundle, summary = build_samples(records,chosen[1],chosen[0],captured_assets=(root,manifest))
            site = target.get('site')
            if (not bundle.get('game_info') and warm_context and
                    (site,chosen[1]) in (('tes-60','/60/index.html'), ('tes-65','/65/index.html'), ('tes-87','/87/index.html'))):
                if site == 'tes-60':
                    from pg_settled_round import archived_irish_openings as archived_openings
                elif site == 'tes-65':
                    from mahjong_ways import archived_openings
                else:
                    from pg_settled_round import archived_aztec_openings as archived_openings
                by_session, sessions, proofs = warm_context
                capture = load[0]
                entry_id = load[2][0].get('fp_row_id')
                stamps = archived_openings(root, by_session[capture], sessions.get(capture, {}), entry_id)
                if stamps:
                    for wrapped, original in zip(records, source_rows):
                        wrapped.update(id=original['fp_row_id'], sha=original.get('sha256'))
                    bundle, summary = build_samples(records, chosen[1], chosen[0], captured_assets=(root, manifest),
                                                    live_verified_openings=stamps)
                    if bundle.get('game_info'):
                        proofs[capture,entry_id] = stamps
            gid=chosen[1].split('/')[1]
            slug=bundle.get('bootstrap_game','')
            norm=lambda s: re.sub('[^a-z0-9]','',s.lower())
            if not bundle['game_info'] or gid!=target['externalId'] and norm(slug)!=norm(target.get('name','')):
                return (0,0,0,0),None
            steps=captured_steps(records,bundle)
            rounds=summary['complete_rounds']
            if not rounds or any(not step['_wallet_ok'] for step in steps):
                return (0,0,0,0),None
            audit = None
            tail = ()
            if len(steps)!=summary.get('round_steps',summary['spin_responses']):
                audit=captured_rounds(records,bundle)
                tail=unfinished_tail(records,source_rows,audit,summary)
                if not tail or len(steps)!=audit['unique_steps']:
                    return (0,0,0,0),None
                steps=steps[:summary.get('round_steps',summary['spin_responses'])]
            # 留出集允许扩展至第二局，首局不能同时充当建模和独立验证样本。
            second=next((i for i,s in enumerate(steps) if i and s['st']==1),len(steps))
            holdout=[s['tw'] for s in steps[second:]]
            covered=bool(holdout and any(holdout) and 0 in holdout)
            qualified=covered and rounds>=8
            features=0
            if qualified and (gid,slug,bundle.get('bootstrap_version'))==('59','ninja-vs-samurai','v2'):
                # 优先选有独立结清奖励的同版导航；不以纯普通局的数量淹没奖励证据。
                audit = audit or captured_rounds(records,bundle)
                qualified = not audit['counts'] and audit['closed_rounds']>=8
                if qualified:
                    features = sum(s['st']==2 and s['nst']==1 for s in steps) + int(any(s.get('evt')==4 for s in steps))
            if qualified and slug == 'shaolin-soccer' and bundle.get('bootstrap_version') == 'v4':
                audit = audit or captured_rounds(records,bundle)
                if audit['counts'] or audit['closed_rounds'] < 8:
                    qualified = False
                else:
                    features = int(bool(audit.get('reward_selections')))
            game_version = (slug,bundle.get('bootstrap_version'))
            if (qualified or independent_of) and game_version in (('leprechaun-riches','v2'),('lucky-clover-riches','v2'),('dreams-of-macau','v2'),('wild-fireworks','v2')):
                import leprechaun_riches,lucky_clover,dreams_macau,wild_fireworks
                handler={'leprechaun-riches':leprechaun_riches,'lucky-clover-riches':lucky_clover,'dreams-of-macau':dreams_macau,'wild-fireworks':wild_fireworks}[slug]
                audit=audit or captured_rounds(records,bundle)
                starts=[i for i,s in enumerate(steps) if s['st']==1]
                if independent_of:
                    # 前窗只供开发。本窗独立留出，前窗优先选完整且覆盖所需玩法的导航。
                    intact=(audit['closed_rounds']>=8 and all(r['closed'] for r in audit['rounds'])
                            and len(steps)==audit['unique_steps'] and not (set(audit['counts'])-{'rejected'}))
                    return (int(intact),-len(required_branch_gaps(handler,steps)),int(covered),rounds),len(steps)
                split=training_boundary(steps,starts,handler)
                qualified=(audit['closed_rounds']>=8 and not (set(audit['counts'])-{'rejected'})
                           and not required_branch_gaps(handler,steps[:split])
                           and any(s['tw'] for s in steps[split:]) and any(not s['tw'] for s in steps[split:]))
            if independent_of and game_version==('mr-hallow-win','v2'):
                import hallow_win
                audit=audit or captured_rounds(records,bundle)
                intact=(audit['closed_rounds']>=8 and all(r['closed'] for r in audit['rounds'])
                        and len(steps)==audit['unique_steps'] and not (set(audit['counts'])-{'rejected'}))
                return (int(intact),-len(hallow_win.development_gaps(steps)),int(covered),rounds),len(steps)
            if independent_of and game_version==('midas-fortune','v4'):
                import symbol_touch
                audit=audit or captured_rounds(records,bundle)
                intact=(audit['closed_rounds']>=8 and all(r['closed'] for r in audit['rounds'])
                        and len(steps)==audit['unique_steps'] and not (set(audit['counts'])-{'rejected'}))
                try:
                    symbol_touch.pools(steps,5,5)
                    pools=any(s['rl']!=s['orl'] for s in steps)
                except symbol_touch.CaptureGap:
                    pools=False
                return (int(intact),int(pools),int(covered),rounds),len(steps)
            if independent_of and game_version==('the-great-icescape','v4'):
                import great_icescape
                audit=audit or captured_rounds(records,bundle)
                intact=(audit['closed_rounds']>=8 and all(r['closed'] for r in audit['rounds'])
                        and len(steps)==audit['unique_steps'] and not (set(audit['counts'])-{'rejected'}))
                return (int(intact),-len(required_branch_gaps(great_icescape,steps)),int(covered),rounds),len(steps)
            if qualified and game_version==('perfect-strike','v4'):
                import perfect_strike
                audit=audit or captured_rounds(records,bundle)
                starts=[i for i,s in enumerate(steps) if s['st']==1]
                split=training_boundary(steps,starts,perfect_strike)
                qualified=(audit['closed_rounds']>=8 and not (set(audit['counts'])-{'rejected'})
                           and not required_branch_gaps(perfect_strike,steps[:split])
                           and any(s['tw'] for s in steps[split:]) and any(not s['tw'] for s in steps[split:]))
            if qualified and (game_version in GAMES or game_version in (('jungle-delight','v4'), ('emperors-favour','v2'), ('heist-stakes','v2'), ('vampires-charm','v4'), ('bikini-paradise','v4'), ('double-fortune','v4'), ('wings-of-iguazu','v4'))):
                audit=audit or captured_rounds(records,bundle)
                qualified=(audit['closed_rounds']==len(audit['rounds'])-int(bool(tail)) and audit['closed_rounds']>=8 and
                           not any(audit['counts'].get(k) for k in ('unreadable','conflicting_duplicate','invalid_round_stake','out_of_sequence')))
                # 优先保留已证明的特殊玩法。更长的一次普通局采样可能没有怪物派彩或免费游戏结束。
                if qualified:
                    features=-len(missing_original_features(slug,steps))
                    import buffalo_reels, fortune_ox, ganesha_gold, raider_jane, perfect_strike, tornado_rampage, cocktail_nights, jurassic_kingdom, mask_carnival, jungle_delight, emperors_favour, heist_stakes, vampires_charm, bikini_paradise, jewels_of_prosperity, great_icescape, double_fortune, wings_of_iguazu
                    handler = {('ganesha-gold','v4'):ganesha_gold,('fortune-ox','v4'):fortune_ox,
                               ('jurassic-kingdom','v4'):jurassic_kingdom,
                               ('mask-carnival','v2'):mask_carnival, ('jungle-delight','v4'):jungle_delight,
                               ('emperors-favour','v2'):emperors_favour, ('heist-stakes','v2'):heist_stakes, ('vampires-charm','v4'):vampires_charm, ('bikini-paradise','v4'):bikini_paradise, ('jewels-of-prosperity','v2'):jewels_of_prosperity, ('the-great-icescape','v4'):great_icescape, ('double-fortune','v4'):double_fortune, ('wings-of-iguazu','v4'):wings_of_iguazu,
                               ('buffalo-win','v2'):buffalo_reels,
                               ('cocktail-nights','v4'):cocktail_nights, ('perfect-strike','v4'):perfect_strike, ('tornado-rampage','v4'):tornado_rampage,
                               ('raider-janes-crypt-of-fortune','v2'):raider_jane}.get((slug,bundle.get('bootstrap_version')))
                    if game_version==('wild-fireworks','v2'):
                        import wild_fireworks
                        handler=wild_fireworks
                    if handler:
                        starts = [i for i,s in enumerate(steps) if s['st']==1]
                        split = training_boundary(steps,starts,handler)
                        # 奖励只在最后一局结清时，它不能同时作为建模和独立留出样本。
                        qualified = not required_branch_gaps(handler,steps[:split])
                        if qualified and handler is bikini_paradise:
                            qualified = not bikini_paradise.holdout_gaps(steps,split)
            if tail:
                tails[id(load)]=[source_rows[number-1] for number in tail]
            return (int(qualified),int(covered),features,rounds),len(steps)
        except (OSError,ValueError,TypeError,KeyError,ArithmeticError,RecursionError):
            return (0,0,0,0),None

    if independent_of:
        primary_entry,primary_assets,original,allowed=independent_of
        eligible=list(independent_loads([anchor,*eligible],anchor,primary_entry,primary_assets,original,allowed))
        if not eligible:
            raise CaptureGap("尚缺原窗位承接、入场版本一致且来自独立批次的同款原局。")
        anchor=eligible.pop(0)
    winner=anchor
    best, checked=score(anchor)
    for candidate in reversed(eligible):
        rank, count=score(candidate)
        if rank>best:
            winner, best, checked=candidate,rank,count
    return winner,checked,tails.get(id(winner),[])


def startup(row, target):
    key = static_key(row)
    if not key or row.get("type") != "document" or not digest(row):
        return None
    if not isinstance(row.get("mime"), str) or row["mime"].lower().split(";")[0].strip() not in ("text/html", "application/xhtml+xml"):
        return None
    path = key[1].lower()
    if target.get("brand") == "PG" and path == f"/{target.get('externalId')}/index.html":
        return 3
    if path.endswith("/index.html"):
        return 2
    # PG 常用 entry.html 跳转到真实游戏，单有该包装页不足以证实已载入游戏。
    return None if target.get("brand") == "PG" and path.endswith("/entry.html") else 1


def select_rows(header, root, *, independent_of=None, review_selection=None, round_sources=None, related=None, inspect_vendor=None):
    from reader import _body_path, _disk_body

    archive = header["fp_archive"]
    sessions = archive.get("session_ids") if isinstance(archive, dict) else None
    target = header.get("target_game")
    if (not isinstance(archive, dict) or not isinstance(target, dict) or not isinstance(target.get("site"), str) or
            target.get("site") != f"tes-{target.get('externalId')}" or archive.get("version") not in (1, 2) or
            not isinstance(sessions, list) or not sessions or
            any(not isinstance(s, str) or not re.fullmatch(r"[a-f0-9]{32}", s) for s in sessions)
            or len(set(sessions)) != len(sessions)):
        raise ValueError("FP 单游戏归档的身份或批次索引不完整，请重新整理已保存的归档。")
    typed = archive["version"] == 2
    extensions = archive.get("object_extensions") if typed else {}
    objects = archive.get("objects", {})
    if (not isinstance(extensions, dict) or not isinstance(objects, dict)
            or any(not re.fullmatch(r"[a-f0-9]{64}", key) or key not in objects
                   or not isinstance(ext, str) or not re.fullmatch(r"\.[a-z0-9]{1,8}", ext)
                   for key, ext in extensions.items())):
        raise ValueError("FP 正文后缀索引无效。")
    by_session = {s: [] for s in sessions}
    for row in header["rows"]:
        if not isinstance(row, dict) or not isinstance(row.get("fp_batch_id"), str) or row["fp_batch_id"] not in by_session:
            raise ValueError("FP 网络记录无法对应到已登记的批次。")
        key = row.get("sha256")
        if key is not None or row.get("body") is not None:
            if (not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{64}", key)
                    or row.get("body") != "bodies/" + key + extensions.get(key, ".bin")
                    or typed and (key not in objects or objects[key] != row.get("size"))):
                raise ValueError("FP 网络记录与正文索引不符。")
        by_session[row["fp_batch_id"]].append(row)

    if inspect_vendor and target.get("brand") in {"PP","IGT","RT"}:
        inspect_vendor(target,root,by_session)
    checked = {}
    loads = []
    for sid, rows in by_session.items():
        starts = []
        for index, row in enumerate(rows):
            rank = startup(row, target)
            if not rank:
                continue
            sha = digest(row)
            if sha not in checked:
                body = _disk_body(_body_path(root, row["body"]), row["size"], sha)
                checked[sha] = bool(re.search(rb"<(?:!doctype\s+html|html|head|body|canvas)\b", body[:4096], re.I))
            if checked[sha]:
                starts.append((index, rank, static_key(row), sha))
        # 每窗取最初游戏导航的路径；随后同路径再次导航时分开核对。
        first = max(starts, key=lambda item: item[1], default=None)
        marks = [s for s in starts if first and s[2] == first[2]] or [(0, 0, None, None)]
        for number, (index, rank, key, sha) in enumerate(marks):
            end = marks[number + 1][0] if number + 1 < len(marks) else len(rows)
            part = rows[index if number else 0:end]
            assets = defaultdict(set)
            for row in part:
                asset = static_key(row)
                if asset and not external_tag_manager(asset,key) and (body_hash := digest(row)):
                    assets[asset].add(body_hash)
            has_loader = any(PurePosixPath(asset[1]).suffix.lower() in (".js", ".mjs", ".wasm") for asset in assets)
            if not has_loader:
                has_loader = any(r.get("type") == "script" and digest(r) and
                                 not external_tag_manager(static_key(r),key) for r in part)
            started = rows[index].get("started") if rows else None
            loads.append((sid, (key, sha), part, assets, has_loader, started or ""))

    # 优先已有启动脚本的完整加载；最后才考虑只抓到 HTML 的窗口。
    loads.sort(key=lambda item: (item[4], item[5]))
    eligible_loads = loads
    if round_sources is not None:
        eligible_loads = [item for item in loads if
                          (item[0], archive.get("sessions", {}).get(item[0], {}).get("fp_window_id")) in round_sources]
        if not eligible_loads:
            raise CaptureGap("原票录制编号和窗口与归档不符，无法选取验收回合。")
    rejected = []
    for load in reversed(eligible_loads):
        base, entry, base_rows, base_assets, has_loader, started = load
        if not entry[0]:
            continue
        ambiguous = [key[1] for key, versions in base_assets.items() if len(versions) > 1]
        if ambiguous:
            rejected.extend(ambiguous)
            continue
        break
    else:
        detail = "同次启动存在版本冲突：" + ", ".join(sorted(set(rejected))[:6]) if rejected else "缺少可核验的游戏启动 HTML"
        reason = "FP 归档" + detail + "。请在一个窗口完整加载游戏并保存。"
        if not review_selection:
            raise CaptureGap(reason)
        review_selection([reason])
        # 无法绑定完整版本时仅允许导出本游戏编号目录内的单窗原件。
        folder = '/' + str(target.get('externalId')) + '/'
        def count_scoped(load):
            return sum(k[1].startswith(folder) and len(v)==1 for k,v in load[3].items())
        candidate=max(eligible_loads,key=lambda load:(count_scoped(load),load[5]))
        if not count_scoped(candidate):
            raise ValueError('该归档没有可归属于目标游戏的前端正文，无法写出游戏文件。')
        return candidate[2], dict(startup_session=candidate[0],round_session=candidate[0],startup_path='',
                                  startup_script_seen=candidate[4],partial_only=True,session_count=len(sessions))

    exact_requests = {r["url"] for r in base_rows if static_key(r)}
    requested_keys = {static_key(r) for r in base_rows}
    extras = defaultdict(dict)
    unproven = set()
    for other_load in loads:
        _, origin_entry, rows, source, *_ = other_load
        if rows is base_rows:
            continue
        agrees = same_version(entry,base_assets,origin_entry,source)
        for row in rows:
            key = static_key(row)
            sha = digest(row)
            if not key or key in base_assets or not sha or external_tag_manager(key,entry[0]):
                continue
            # 未证同版的响应只有在原请求携带可独立核对的内容摘要时才能补入。
            requested = row["url"] in exact_requests
            fingerprint = requested and any(sha.startswith(token) for token in
                re.findall(r"(?<![a-f0-9])[a-f0-9]{12,64}(?![a-f0-9])", row["url"].lower()))
            if agrees or fingerprint:
                extras[key][sha] = row
            elif requested:
                unproven.add(key)
    selected = list(base_rows)
    unresolved, optional = [], []
    for key, variants in extras.items():
        if len(variants) == 1:
            selected.append(next(iter(variants.values())))
        else:
            (unresolved if key in requested_keys else optional).append(key[1])
    if unresolved:
        if not review_selection:
            raise CaptureGap("启动批次缺少原件，补抓中同一路径有多个版本：" + ", ".join(sorted(set(unresolved))[:6]) +
                             "。请在同一次启动时加载该资源后保存。")
        review_selection(["启动批次缺件，其他批次保存了不同版本，将排除该资源：" + p for p in sorted(set(unresolved))])
    supplementary=len(selected)-len(base_rows)
    static_rows=[r for r in selected if static_key(r)]
    if independent_of:
        live_entry,live_files,original,windows=independent_of
        allowed={sid for sid in sessions if archive["sessions"][sid].get("fp_window_id") in windows}
        independent_of=(live_entry,live_files,original,allowed)
    proofs = {}
    chosen, checked, tail=sample_session(eligible_loads,load,static_rows,target,root,independent_of,
                                        (by_session,archive.get('sessions',{}),proofs))
    if chosen is not load:
        selected=static_rows+[r for r in chosen[2] if not static_key(r)]
    if tail:
        excluded={id(r) for r in tail}
        selected=[r for r in selected if id(r) not in excluded]
    menu_session = None
    if target.get('brand') == 'PG' and re.fullmatch(r'/[1-9]\d*/index\.html', entry[0][1]):
        selected, menu_session = add_menu_rule(selected, loads, load, chosen, archive, root)
    # 合并仅用于计奖证据。启动、钱包、动作顺序继续按各自导航处理。
    if related is not None:
        main = {k for k in load[3] if k[1].startswith(entry[0][1].rsplit('/',1)[0]+'/assets/main/index.')
                and k[1].endswith('.js')}
        for number, candidate in enumerate(loads, 1):
            sid, other_entry, part, assets, *_ = candidate
            window = archive.get('sessions',{}).get(sid,{}).get('fp_window_id')
            reason = ''
            # 其他工作单只能补充建模，不能替代指定工作单的独立验收。
            supplemental=round_sources is not None and (sid,window) not in round_sources
            if not part:
                # 保留空批次的排除记录。没有首行或回合，不能充当建模或留出证据。
                reason = '该归档批次没有网络记录'
            elif candidate is not load and (not main or not main.issubset(assets)
                    or not same_version(entry,load[3],other_entry,assets)):
                reason = '入口、主脚本或共有静态资源版本无法一致核实'
            related.append(dict(number=number, primary=candidate is chosen, window=window,
                                opening_row=part[0].get('fp_row_id') if part else None, supplemental=supplemental,
                                excluded=reason, rows=[] if reason else part))
    stamps = proofs.get((chosen[0],chosen[2][0].get("fp_row_id")))
    return selected, {"startup_session": base, "round_session":chosen[0],"round_start_row":chosen[2][0].get("fp_row_id"),
                      **({"verified_archive_openings": stamps} if stamps else {}),
                      **({"verified_mahjong_openings": stamps} if stamps and target.get('site') == 'tes-65' else {}),
                      "menu_rule_session": menu_session,
                      "ranked_sample_steps":checked,
                      "unfinished_tail":{"steps":sum(r.get('status')==200 for r in tail),
                                         "pending_requests":sum(r.get('status') is None for r in tail),
                                         "first_spin_row":tail[0]['fp_row_id'],"last_spin_row":tail[-1]['fp_row_id']} if tail else None,
                      **({"empty_sessions": [sid for sid in sessions if not by_session[sid]]}
                         if any(not by_session[sid] for sid in sessions) else {}),
                      "session_count": len(sessions), "archive_rows": len(header["rows"]),
                      "startup_path": entry[0][1], "startup_sha256": entry[1], "startup_script_seen": has_loader,
                      "unselected_optional_conflicts": sorted(set(optional))[:16],
                      "requested_without_version_match": sorted(key[1] for key in unproven - extras.keys())[:16],
                      "startup_rows": len(base_rows), "supplemental_static_paths": supplementary,
                      "skipped_ambiguous_paths": sorted(set(rejected))[:6],
                      "archive_conflicts": len(archive.get("conflicts", []))}


def inspect_archive(path):
    from reader import read_capture
    meta = {}
    rows, notes = read_capture(path, metadata=meta)
    if "fp_selection" not in meta:
        raise ValueError("请选择带累计 manifest.json 的单款 FP 游戏文件夹。")
    count = total = 0
    for row in rows:
        if static_key(row) and row["status"] == 200 and row["has_body"]:
            total += len(row["read"]())
            count += 1
    return {"game": meta.get("target_game", {}).get("site"), **meta["fp_selection"],
            "checked_static_responses": count, "checked_bytes": total, "warnings": notes}
