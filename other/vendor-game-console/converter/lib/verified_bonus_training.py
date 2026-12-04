"""只取已核验前窗中的完整奖励母局供建模。重入必须与上一条原始结算吻合。"""
from collections import defaultdict
import json


def continuous(items):
    if not items or items[0][2]['st']!=1 or items[-1][2]['nst']!=1:
        return False
    for (nav,_,a,_),(next_nav,_,b,opening) in zip(items,items[1:]):
        if (a['psid']!=b['psid'] or a['nst']!=b['st'] or b['st']==1 or a['bl']!=b['blb']
                or a['cs']!=b['cs'] or a['ml']!=b['ml'] or b['tb']!=0):
            return False
        if nav!=next_nav and (not opening or any(opening.get(k)!=a.get(k) for k in
                ('sid','psid','st','nst','bl','rl','fs','aw','cs','ml'))):
            return False
    return True


def extra_rounds(root,session,entry,sha,paths,bundle,known):
    from reader import _disk_body,_body_path
    from fp_sources import static_key,digest,same_version,external_tag_manager
    from offline_samples import VERIFY,_origin,_session,_envelope
    from capture_round_audit import captured_rounds
    from compile_engine import captured_steps
    from hallow_development import spin_path
    game=bundle['bootstrap_game']
    if game not in ('wild-fireworks','lucky-clover-riches','dreams-of-macau'):
        return [],[],set()
    route=spin_path(game)
    origin=bundle['bootstrap_origin']
    info=next(iter(bundle['game_info'].values()))
    gid=int(entry[1].split('/')[1])
    def body(row):
        if not digest(row) or len(row['sha256'])!=64:
            raise ValueError('补充回合缺少原件摘要')
        return _disk_body(_body_path(root,row['body']),row['size'],row['sha256'])
    def wrap(row):
        return dict(row,has_body=True,read=lambda:body(row))
    rows=[r for r in json.loads((root/'manifest.json').read_bytes())['rows'] if r.get('fp_batch_id')==session]
    navs=[]
    for r in rows:
        if static_key(r)==entry:
            navs.append([])
        if navs:
            navs[-1].append(r)
    anchor=None
    verified=set()
    grouped=defaultdict(list)
    invalid=set()
    seen={}
    for records in navs:
        first=records[0]
        assets=defaultdict(set)
        for r in records:
            if (k:=static_key(r)) and not external_tag_manager(k,entry) and (h:=digest(r)):
                assets[k].add(h)
        if digest(first)!=sha or any(len(v)!=1 or k[1] in paths and v!={paths[k[1]]} for k,v in assets.items()):
            anchor=None
            continue
        # 规则与赔付表正文已由调用者逐份复核。早期导航只需再次定位唯一同版主脚本。
        mains=[p for p in paths if '/assets/main/index.' in p and p.endswith('.js')]
        if len(mains)==1 and any(k[1]==mains[0] and v=={paths[mains[0]]} for k,v in assets.items()):
            anchor=assets
        if not anchor or not same_version((entry,sha),assets,(entry,sha),anchor):
            continue
        # 复读共同加载器，避免以清单里的摘要代替原件。
        for r in records:
            k=static_key(r)
            key=(r.get('body'),r.get('size'),digest(r))
            if k in anchor and digest(r) and key not in verified and k[1].endswith(('.html','.js','.css','.json','.wasm')):
                body(r)
                verified.add(key)
        authenticated=False
        opened=False
        opening=None
        for r in records:
            if r['method']!='POST':
                continue
            host,path=_origin(r['url'])
            if host!=origin or path not in (*VERIFY,route,route.rsplit('/',1)[0]+'/GameInfo/Get'):
                continue
            try:
                row=wrap(r)
                doc=_envelope(row)
                if path in VERIFY:
                    _session(doc,gid,game,info.get('cc',''))
                    authenticated=True
                    continue
                if path!=route:
                    opened=authenticated and all(doc.get(k)==info.get(k) for k in ('cs','ml','mxl','wt','cc','fb'))
                    opening=doc.get('ls',{}).get('si')
                    continue
                si=doc['si']
                parent=str(si['psid'])
                sid=str(si['sid'])
                if not opened:
                    invalid.add(parent)
                if sid in seen:
                    if seen[sid]!=si:
                        invalid.update((parent,str(seen[sid]['psid'])))
                    continue
                seen[sid]=si
                grouped[parent].append((first['fp_row_id'],row,si,opening))
            except (OSError,KeyError,ValueError,TypeError):
                opened=False
    result,proof,ids=[],[],set()
    for parent,items in grouped.items():
        keys={parent,*(str(t[2]['sid']) for t in items)}
        if parent in invalid or known.intersection(keys) or not any(t[2]['st']==21 for t in items):
            continue
        if not continuous(items):
            continue
        evidence=[t[1] for t in items]
        audit=captured_rounds(evidence,bundle)
        steps=captured_steps(evidence,bundle)
        if (audit['counts'] or audit['closed_rounds']!=1 or len(steps)!=len(items)
                or not all(s['_wallet_ok'] for s in steps)):
            continue
        result.extend(steps)
        ids.update(keys)
        proof.append(dict(entries=sorted({t[0] for t in items}),rows=[r['fp_row_id'] for r in evidence],
                          sha256=[r['sha256'] for r in evidence]))
    return result,proof,ids
