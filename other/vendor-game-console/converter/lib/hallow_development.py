"""只从本款同族、同版前序导航取得建模样本。当前窗的留出、付费数和验收独立。"""
import hashlib
from pathlib import Path
from urllib.parse import urlsplit

from ways_engine import require_sample as need


GAMES={'mr-hallow-win':('35',20),'leprechaun-riches':('60',36),
       'dreams-of-macau':('79',30),'lucky-clover-riches':('1601012',30),
       'wild-fireworks':('83',20),'the-great-icescape':('53',25),'midas-fortune':('1402846',25)}


def version(game):
    return 'v4' if game in ('the-great-icescape','midas-fortune') else 'v2'

def spin_path(game):
    return f'/game-api/{game}/{version(game)}/' + ('spin' if game in ('wild-fireworks','midas-fortune') else 'Spin')


def contract(bundle):
    from offline_samples import _origin
    info=next(iter(bundle['game_info'].values()))
    game=bundle.get('bootstrap_game')
    path=spin_path(game)
    origins=sorted(k for k,v in bundle['origin_routes'].items() if 'POST '+path in v)
    need(game in GAMES and bundle.get('bootstrap_version')==version(game)
         and bundle['spin_paths']==[path] and len(origins)==1,'同款独立来源的协议或接口来源不唯一')
    return game,origins,[info.get(k) for k in ('cs','ml','mxl','wt','cc','fb','maxwm')]


def identities(rows,game):
    from offline_samples import _envelope,GameResponseError
    found=set()
    for row in rows:
        if row['method']!='POST' or urlsplit(row['url']).path!=spin_path(game):
            continue
        if row['status']!=200 or row.get('_game_error'):
            continue
        try:
            si=_envelope(row)['si']
        except GameResponseError:
            continue
        need(bool(si.get('sid') and si.get('psid')),'同款有原局缺少身份')
        found.update(str(si[k]) for k in ('sid','psid'))
    need(bool(found),'没有可核对的同款局号')
    return found


def previous(folder,meta,directory,manifest,primary_rows,primary_bundle,sources,job=None,expected_family=None,cache=None):
    from reader import read_capture
    from offline_samples import build_samples
    from capture_round_audit import captured_rounds
    from compile_engine import captured_steps
    from shaolin_lineage import eligible_family
    from fp_sources import static_key
    selected=meta['fp_selection']
    game=contract(primary_bundle)[0]
    number,size=GAMES[game]
    family,lineage=eligible_family(folder,'tes-'+number,meta.get('round_window'),job,expected_family)
    parents={r['window']:r for r in lineage[1:]}
    entry=(manifest['entry']['origin'],manifest['entry']['path'])
    sha=selected.get('startup_sha256')
    need(parents and entry[1]==f'/{number}/index.html' and sha and len(sha)==64,'尚无可核实的同款同族前窗与入口版本')
    files={}
    for item in manifest['assets']:
        if item.get('origin') and item.get('source_sha256'):
            files.setdefault((item['origin'],item['path']),set()).add(item['source_sha256'])
    paths={s['path']:s['sha256'] for s in sources if s.get('rules') or s.get('paytable')}
    main=[k for k in files if k[1].startswith(f'/{number}/assets/main/index.') and k[1].endswith('.js')]
    need(len(main)==1 and len(files[main[0]])==1 and paths,'本次未唯一核实同款主脚本与规则来源')
    paths[main[0][1]]=next(iter(files[main[0]]))
    path=Path(folder)
    stamp=((path/'manifest.json') if path.is_dir() else path).stat()
    key=(stamp.st_mtime_ns,stamp.st_size,family,tuple(parents),selected['round_session'],entry,sha,
         tuple(sorted(paths.items())),frozenset((k,h) for k,v in files.items() for h in v))
    obj=cache.get(key) if cache is not None else None
    if obj is None:
        other={}
        rows,_=read_capture(folder,metadata=other,expected_revision=meta.get('revision'),
                            independent_of=((entry,sha),files,selected['round_session'],set(parents)))
        pick=other['fp_selection']
        parent=parents.get(other.get('round_window'))
        need(parent and pick['round_session']!=selected['round_session'],'开发窗须为独立的同族前窗')
        seen=set()
        for r in rows:
            asset=static_key(r)
            if asset and asset[1] in paths and r['status']==200 and r.get('has_body'):
                digest=hashlib.sha256(r['read']()).hexdigest()
                need(files.get(asset)=={digest} and paths[asset[1]]==digest,'前窗主脚本、规则或赔付表与当前版本不同')
                seen.add(asset[1])
        need(seen==set(paths),'前窗尚缺核实同版所需的原件')
        bundle,_=build_samples(rows,entry_path=entry[1],entry_origin=entry[0],captured_assets=(directory,manifest),separate_wallet=True)
        audit=captured_rounds(rows,bundle)
        steps=captured_steps(rows,bundle)
        # 明确拒绝的响应单列，不能进入样本。任何缺步、冲突或钱包差异均拒用。
        need(not (set(audit['counts'])-{'rejected'}) and audit['closed_rounds']>=8
             and all(r['closed'] for r in audit['rounds']) and len(steps)==audit['unique_steps']
             and all(s['_wallet_ok'] for s in steps),'同款前窗缺完整原局或结算有差异')
        source=dict(root=family,task=parent['task'],window=parent['window'],primary_task=lineage[0]['task'],
                    session=pick['round_session'],start=pick['round_start_row'],primary_session=selected['round_session'],
                    paid_rounds=audit['closed_rounds'],steps=len(steps),excluded=audit['counts'],assets=paths,entry=sha)
        from verified_bonus_training import extra_rounds
        ids=identities(rows,game)
        extra,proof,more=extra_rounds(path if path.is_dir() else path.parent,pick['round_session'],entry,sha,paths,bundle,ids)
        if extra:
            source.update(extra_bonus_rounds=proof,extra_steps=len(extra))
        obj=steps+extra,source,contract(bundle),ids|more
        if cache is not None:
            cache.clear()
            cache[key]=obj
    steps,source,settings,ids=obj
    need(settings==contract(primary_bundle),'开发与验收的公开档位、版本或来源不符')
    need(not ids.intersection(identities(primary_rows,game)),'开发与验收含相同回合')
    train,compared=disjoint_training(captured_steps(primary_rows,primary_bundle),steps,size)
    return dict(steps=train,all_steps=steps,source={**source,**compared})
def disjoint_training(primary,previous,size=20):
    """只排除整局重复的开发样本，不修改验收局、留出边界或原始流水。"""
    from shaolin_lineage import original_boards,compare_boards
    excluded=original_boards(primary,size)
    original_boards(previous,size)
    used=set()
    dropped=[]
    kept=[]
    start=0
    for index,s in enumerate(previous,1):
        if s['nst']!=1:
            continue
        group=previous[start:index]
        digest=next(iter(original_boards(group,size)))
        if digest in excluded or digest in used:
            dropped.append(dict(first=start+1,last=index,sha256=digest,
                                reason='primary_overlap' if digest in excluded else 'development_duplicate'))
        else:
            used.add(digest)
            kept.extend(group)
        start=index
    need(len(used)>=8,'排除重复整局后，同款前窗不足八个独立回合')
    return kept,dict(**compare_boards(primary,kept,size),excluded_rounds=dropped,training_steps=len(kept))

