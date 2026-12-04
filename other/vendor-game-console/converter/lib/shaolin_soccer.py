"""少林足球原版图集计线、普通球员变化及同父局选人。调用者提供本款原始规则和贴图。"""
from decimal import Decimal
from io import BytesIO
import re
from PIL import Image

def require(value, message):
    if not value: raise ValueError(message)

def extract(paytable, css, png, declared):
    expected = ['s_wild','s_scatter','h_p1','h_p2','h_p3','h_p4','h_p5','l_a','l_k','l_q','l_j','l_10']
    enums = ['WILD','SCATTER','PLAYER_1','PLAYER_2','PLAYER_3','PLAYER_4','PLAYER_5','ACE','KING','QUEEN','JACK','TEN']
    require(all(re.search(r"\['"+tag+r"'\]=0x"+format(i,'x')+r"\]='"+tag+"'", declared) for i,tag in enumerate(enums)),
            '原脚本未确认证实的符号编号')
    groups = paytable['data']
    symbols=groups[0]['segment_content'][0]['content']
    require([row['icon']['img_src'][0].split()[-1] for row in symbols]==expected,'赔率表与原版十个普通符号不符')
    pays={i:{int(k):int(v) for pair in row['value']['table'] for k,v in pair.items()} for i,row in enumerate(symbols) if i>=2}
    tags=groups[-1]['segment_content'][0]['content']
    tiles={int(i):(int(x),int(y),int(h),int(w)) for i,x,y,h,w in re.findall(
        r'\.paytable_paylines\.payline_(\d+)\{background-position:-(\d+)px -(\d+)px;height:(\d+)px;min-height:\d+px;min-width:\d+px;width:(\d+)px',css)}
    require(tags==['paytable_paylines payline_'+str(i).zfill(2) for i in range(1,26)] and set(tiles)==set(range(1,26)),
            '原图线号次序不符')
    atlas=Image.open(BytesIO(png)).convert('RGBA')
    require(atlas.size==(1014,128), '本款原始支付线图大小不符')
    lines=[]
    for n in range(1,26):
        x,y,h,w=tiles[n]
        require((h,w)==(62,76),'每线原图切片尺寸有误')
        line=[]
        for reel in range(5):
            ix=x+(2*reel+1)*w//10
            lit=[row for row in range(4) if atlas.getpixel((ix,y+(2*row+1)*h//8))==(255,255,255,255)]
            require(len(lit)==1,'每轴本线必须亮一格')
            line.append(4*reel+lit[0])
        lines.append(line)
    require(len(set(map(tuple,lines)))==25,'支付线图有重复')
    return lines,pays


import hashlib
import json
from ast import literal_eval
from pg_schema import TABLE,LOOKUP,MODULE,_aliases,JOIN
from ways_engine import require_sample
FAMILY="shaolin-player-lines"
GAPS=["五种球员的奖励次数和仅保留所选球员有原规则。原站选项3、4、5的完整独立奖励链、五档原版抽样概率和自动选人输入标志尚待核验。"]
ROOT="/67/"
SOURCES={"script":("assets/main/index.6cc2d.js","15e7b3394ec323997f7233d4b28d9b821aa7c0a38f1f06fa4a9df0e1f2375965"),
         "line_image":("80eb3cfb89.f55a5.png","d18fee33fac4f8fd6d2d79940799bda341516eb16b9c25bc8c3c47d656c1e838"),
         "line_css":("e8c6519b34.dc0ff.css","a78f88bac15c57dad87ce395dba7ab6d54bcb73c7fbdb2a8b1cd776555165f04"),
         "paytable":("c6c47eb601.90d2b.json","0d1f52b0ae4da4e466a449365d37467864be989d71e3309facaba14cd74d5f7b")}
def matches(identity,wording):
    return identity==("shaolin-soccer","v4") and all(x in wording for x in ("25 bet lines (fixed)","4, 6, 8, 10 and 12 free spins","only player symbol","5-reel, 4-row","will be transformed"))
def training_gaps(steps):
    gaps=[]
    if not any(s["st"]==31 for s in steps) or not any(s["st"]==32 and s["nst"]==1 for s in steps):
        gaps.append("少林足球需原选人回包、完整免费奖励及结清后独立验证局。")
    return gaps
def _module(js,name):
    mods=list(MODULE.finditer(js)); l,t=LOOKUP.search(js),TABLE.search(js)
    require(l and t and l[3]==t[1],"本款主脚本符号表无法读取")
    words=literal_eval(t[3]);offset=int(l[5],16)
    i=next(i for i,m in enumerate(mods) if m[1]==name)
    source=js[mods[i].end():mods[i+1].start()]
    aliases=_aliases(_aliases({l[1]},js[:mods[0].start()]),source)
    def sub(m):
        x=int(m[2],16)-offset
        return repr(words[x]) if m[1] in aliases and 0<=x<len(words) else m[0]
    source=re.sub(r"\b(\w+)\((0x[0-9a-f]+)\)",sub,source)
    return JOIN.sub(lambda m:"'"+m[1]+"".join(re.findall(r"'(\w*)'",m[2]))+"'",source)
def compile_family(steps, gameinfo, tables, wording, split, directory, manifest, line_sources, independent=()):
    from emitter import audit_native_steps
    train=[*independent,*steps[:split]];gaps=training_gaps(train);require_sample(not gaps," ".join(gaps))
    material={}
    for role,(name,sha) in SOURCES.items():
        items=[row for row in manifest['assets'] if row['path']==ROOT+name and row['source_sha256']==sha]
        require(items,'本款素材未匹配:'+name)
        raw=(directory/items[0]['file']).read_bytes()
        if role=='line_image':
            require(hashlib.sha256(Image.open(BytesIO(raw)).convert('RGBA').tobytes()).hexdigest()=='89891807d8f086e638f193f36267a413a0bed76328481c0eed657b23b6f35815','本款线图像素与原图不符')
        else:require(hashlib.sha256(raw).hexdigest()==sha,'本款素材摘要变化:'+name)
        line_sources.append(dict(path=ROOT+name,sha256=sha,role="shaolin_"+role));material[role]=raw
    js=material['script'].decode()
    require("[0x4,0x6,0x8,0xa,0xc]" in _module(js,'FreeSpinSelectionController'),'原选人次数不匹配')
    lines,pays=extract(json.loads(material['paytable']),material['line_css'].decode(),material['line_image'],_module(js,'FreeSpinSelectionItem'))
    require(gameinfo.get('mxl')==25 and len(tables)==1 and tables[0]==[{str(k):v for k,v in pays[i].items()} for i in range(2,12)],'赔率和下注档不匹配')
    reels=[]
    for st in (1,32):
        banks=[[] for _ in range(5)]
        for s in train:
            if s['st']!=st:continue
            board=s.get('orl') or s['rl']
            if st==32:
                require(all(i not in range(2,7) or i==s['ss'] for i in board),'免费盘出现其他球员')
                board=[-1 if i==s['ss'] else i for i in board]
            for c in range(5):banks[c].append(board[4*c:4*c+4])
        require(all(banks),'本模式缺少原版列样本')
        reels.append(banks)
    model=dict(schema=1,family=FAMILY,implementation='shaolin_soccer',width=5,height=4,base_bet=25,coins=gameinfo['cs'],levels=gameinfo['ml'],
               flags={k:train[0][k] for k in ('pf','wt','wk')},win_thresholds=[gameinfo['wt'][k] for k in ('mw','bw','mgw','smgw')],
               lines=lines,paytable=pays,reel_sets=reels)
    return model,audit_native_steps(model,steps,split)

def _raw_ids(records):
    from offline_samples import _envelope, _origin
    from pg_player_selection import SPIN, SELECTION
    return {_envelope(r)["si"]["sid"] for r in records if r["method"]=="POST" and r["status"]==200
            and not r.get("_game_error") and _origin(r["url"])[1] in (SPIN,SELECTION)}

def _contract(bundle):
    from pg_player_selection import SPIN
    info=next(iter(bundle['game_info'].values()))
    origins=sorted(key for key,routes in bundle['origin_routes'].items() if 'POST '+SPIN in routes)
    return (bundle.get('bootstrap_game'),bundle.get('bootstrap_version'),origins,bundle.get('spin_paths'),
            src_hash(bundle),[info.get(k) for k in ('cs','ml','mxl','wt','cc')])

def independent_development(folder, meta, directory, manifest, primary_rows, primary_bundle, job=None, expected_family=None, cache=None):
    """同一只读入口用于实时原窗与正式作业。两条导航独立解码，只继续使用前序合法原窗。"""
    from collections import defaultdict
    from reader import read_capture
    from offline_samples import build_samples
    from compile_engine import captured_steps
    from capture_round_audit import captured_rounds
    from pg_capture import verify_replay
    from shaolin_lineage import eligible_family,compare_boards
    from pathlib import Path
    selected=meta['fp_selection']
    family,lineage=eligible_family(folder,'tes-67',meta.get('round_window'),job,expected_family)
    ancestors={r['window'] for r in lineage[1:]}
    entry=(manifest['entry']['origin'],manifest['entry']['path'])
    entry_hash=selected.get('startup_sha256')
    require_sample(bool(ancestors and re.fullmatch(r'[a-f0-9]{64}',entry_hash or '')),'当前原票尚无可用的前序窗或同版入口摘要。')
    files=defaultdict(set)
    for item in manifest['assets']:
        if item.get('origin') and item.get('source_sha256'):
            files[(item['origin'],item['path'])].add(item['source_sha256'])
    require_sample(any(path.endswith('/'+SOURCES['script'][0]) and SOURCES['script'][1] in digests for (_,path),digests in files.items()),'本窗原版主脚本的来源和版本尚未核实。')
    archive=(Path(folder)/'manifest.json') if Path(folder).is_dir() else Path(folder)
    stamp=archive.stat()
    key=(stamp.st_mtime_ns,stamp.st_size,family,tuple(sorted(ancestors)),selected['round_session'],entry,entry_hash,
         frozenset((origin,path,v) for (origin,path),digests in files.items() for v in digests))
    previous=cache.get(key) if cache is not None else None
    if previous is None:
        other={}
        rows,_=read_capture(folder,metadata=other,expected_revision=meta.get('revision'),
                            independent_of=((entry,entry_hash),files,selected['round_session'],ancestors))
        member=next((r for r in lineage[1:] if r['window']==other.get('round_window')),None)
        require_sample(member is not None,'独立导航与预先核准的同族前序窗不符。')
        bundle,_=build_samples(rows,entry_path=entry[1],entry_origin=entry[0],captured_assets=(directory,manifest),separate_wallet=True)
        require_sample(bundle.get('game_info') and bundle.get('pg_binary'),'开发窗缺完整可解码的原始入场。')
        audit=captured_rounds(rows,bundle);steps=captured_steps(rows,bundle)
        require_sample(audit['closed_rounds']>=8 and not audit['counts'] and all(r['closed'] for r in audit['rounds']) and
                       all(s['_wallet_ok'] for s in steps) and verify_replay(bundle)['passed'] and not training_gaps(steps),
                       '独立开发批须有完整原版选人、免费结清与可回读的原局。')
        pick=other['fp_selection']
        provenance=dict(root=family,task=member['task'],sequence=member['sequence'],primary_task=lineage[0]['task'],
                        lineage=lineage,session=pick['round_session'],start=pick['round_start_row'],steps=len(steps),
                        paid_rounds=audit['closed_rounds'],schema=src_hash(bundle),primary_session=selected['round_session'])
        previous=(steps,provenance,_raw_ids(rows),_contract(bundle))
        if cache is not None:
            cache.clear();cache[key]=previous
    steps,provenance,sids,contract=previous
    require_sample(contract==_contract(primary_bundle),'独立开发批的原站、协议、公开档位、币种或阈值不符。')
    require_sample(not (sids & _raw_ids(primary_rows)),'独立归档与本次验收出现重复回合编号。')
    compared=compare_boards(captured_steps(primary_rows,primary_bundle),steps)
    return dict(steps=steps,source={**provenance,**compared})

def src_hash(bundle):
    return hashlib.sha256(json.dumps(bundle['pg_binary'],sort_keys=True,separators=(',',':')).encode('utf8')).hexdigest()
