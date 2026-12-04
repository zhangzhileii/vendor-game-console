"""忍者 vs 武侍的原局核对。起转、选角、指定 Wild 轴是外部随机输入，不能从派彩倒推。"""
import hashlib
import json
import re
from collections import Counter
from decimal import Decimal
from io import BytesIO
from PIL import Image
from ways_engine import CaptureGap, RuleGap

SOURCE = {
    "/59/assets/main/index.48b3c.js":"45fb6b556da353eaf0c13f7679366db8c53fdfbc54930bd5790594b1956e57c1",
    "/59/420e965cde.3f812.json":"986bb4276869a8718187865da395a2ac4dbfab85a2e18624e639aa71bdb7c055",
    "/59/bdf89dfe5a.14290.json":"c65c3abd8b0df667820c4ec7b04e7b93602e2512b45376fd254cad207cd20f27",
    "/59/b76038eb6b.96c2d.css":"14375813a2fd4a895e782f74a6236c5d7143467854ebc052c6817a3099110f27",
    "/59/fd0fe7d1a4.ddaa6.png":"272efede6625060d71f4f0003c6b9cf7dff16e8643a7955a0b39228b2b8d3dfb",
}

def require(ok,reason):
    if not ok:
        raise RuleGap(reason)

def load_rules(blobs):
    for key,sha in SOURCE.items():
        if key.endswith(".png"):
            # 打包后的图片是 Adam7，保留归档源摘要，并核对完整解码像素。
            img=Image.open(BytesIO(blobs[key]))
            require(img.format=="PNG" and img.size==(116,1480) and hashlib.sha256(img.convert("RGBA").tobytes()).hexdigest()
                    =="d7f63b4abdbe5c399d6113e9fcd62d656a6d45264cdf1bb34d65cec9de4dca0d","原图尺寸或像素不匹配")
        else:
            require(hashlib.sha256(blobs[key]).hexdigest()==sha,"同版源文件校验不符 "+key)
    main,words,doc,css,png=[blobs[k] for k in SOURCE]
    sentences=json.loads(words)["NinjaVsSamuraiFeatures"]
    require("x2, x3 or x5" in sentences["PayoutExplain2"] and "1 to 5 reels" in sentences["PayoutExplain4"] and
            "with 9 free spins" in sentences["PayoutExplain5"],"原版角色、倍率、免费配置不符")
    groups=json.loads(doc)["data"]
    entries=groups[0]["segment_content"][0]["content"]
    by_name={cell["icon"]["img_src"][0]:{int(n):int(v) for item in cell["value"]["table"] for n,v in item.items()}
             for cell in entries if "value" in cell}
    # 本版 GameConstant.SLOT_SYMBOLS 明确列出 0 Wild，1/2 两种 Scatter，3~10 八个普通符号的次序。
    names={0:"paytable_feature_symbols s_wild",**dict(zip(range(3,11),["paytable_symbols "+s for s in
           ("h_ninja","h_samurai","h_shuriken","h_sword","l_a","l_k","l_q","l_j")]))}
    require(set(by_name)==set(names.values()),"原币值和图标表不匹配")
    payouts={symbol:by_name[name] for symbol,name in names.items()}
    image=Image.open(BytesIO(png)).convert("RGBA")
    tags=groups[-1]["segment_content"][0]["content"]
    require(image.size==(116,1480) and tags==["paytable_payline payline_"+str(i).zfill(2) for i in range(1,21)],
            "原始图集尺寸或顺序不符")
    tiles={int(i):int(y) for i,y in re.findall(rb"\.paytable_payline\.payline_(\d+)\{background-position:-1px -(\d+)px;",css)}
    lines=[]
    for i in range(1,21):
        line=[]
        for c in range(5):
            x=1+(2*c+1)*114//10
            chosen=[r for r in range(3) if image.getpixel((x,tiles[i]+(2*r+1)*72//6))==(255,255,255,255)]
            require(len(chosen)==1,"每条原图支付线应在每轴点亮一次")
            line.append(3*c+chosen[0])
        lines.append(line)
    require(len(set(map(tuple,lines)))==20,"原图支付线缺失或重复")
    return lines,payouts

def calculate(rules,prev,s):
    lines,pays=rules
    before=s['orl']; role=s['evt']; free=prev is not None
    require(len(before)==15 and all(type(v) is int and 0<=v<=10 and (v not in (1,2) or 3<=i<12)
            for i,v in enumerate(before)),"原始卷轴或 Scatter 位置错误")
    require(role in ((3,4,5) if free else (0,1,2)),"本步角色不属于当前游戏阶段")
    wilds=s['smri']
    require((isinstance(wilds,list) and 1<=len(wilds)<=5 and len(set(wilds))==len(wilds) and
             all(type(i) is int and 0<=i<5 for i in wilds)) if role in (2,4,5) else wilds is None,"武侍 Wild 轴列表无效")
    # 主游戏忍者的前盘和最终奖励盘不同。输入第二次落定的符号，只以本地原表重算派彩。
    board=(s['rl'] if role==1 else before).copy()
    require(len(board)==15 and all(type(v) is int and 0<=v<=10 and (v not in (1,2) or 3<=i<12)
            for i,v in enumerate(board)),"奖励盘符号或 Scatter 位置错误")
    for c in wilds or ():
        board[c*3:c*3+3]=[0]*3
    mult=s['nm']
    require(mult in ((2,3,5) if role in (1,3,5) else (0,)),"忍者倍率与当前角色不符")
    total=Decimal('0'); unit=Decimal(str(s['cs']))*s['ml'];stake=20*unit
    lw,wp,rwsp={},{},{}
    for index,positions in enumerate(lines,1):
        best=(0,0)
        for sym,chart in pays.items():
            match=0
            for pos in positions:
                if board[pos] not in (0,sym):
                    break
                match+=1
            best=max(best,(chart.get(match,0),match))
        factor,length=best
        if factor:
            k=str(index)
            lw[k]=float(factor*unit);wp[k]=positions[:length];rwsp[k]=factor;total+=factor*unit
    win=total*max(1,mult); aw=win+(Decimal(str(prev['aw'])) if free else 0)
    require(aw<stake*15000,"需核对达到15000倍的原始末步及各项拆账")
    scatter=[x for x in board if x in (1,2)]
    flags=[3 if x==1 else 4 for x in scatter]
    queue=None;extra=None;fs=None;fstc=None
    if free:
        old=prev['evts'] if prev['st']==1 else prev['evts'][1:]
        require(old and role in (old[0],5),"未承接上一原局排在首位的角色")
        extra=s['nevts']
        require(isinstance(extra,list) and Counter(extra)==Counter(flags),"新增角色与本次两种 Scatter 不符")
        queue=old+extra
        used=prev['fs']['s']+1;added=prev['fs']['as']+len(extra);count=prev['fs']['ts']+len(extra)
        nst=2 if count>used else 1;fstc={'2':used}
        fs={'s':used,'as':added,'ts':count,'aw':float(win+Decimal(str(prev['fs']['aw'])))}
    elif len(flags)==3:
        queue=s['evts']
        require(isinstance(queue,list) and Counter(queue)==Counter(flags*3),"初始九步未按三枚 Scatter 构成")
        nst=2;fs={'s':0,'as':0,'ts':9,'aw':0.0}
    else:
        nst=1
    paid=0 if free else stake
    return dict(rl=board,orl=before,st=2 if free else 1,nst=nst,sc=len(scatter),evt=role,smri=wilds,nm=mult,
                fs=fs,evts=queue,nevts=extra,fstc=fstc,ge=[2 if nst==2 else 3 if not free and role else 1,11],
                cs=s['cs'],ml=s['ml'],wp=wp or None,lw=lw or None,rwsp=rwsp or None,
                aw=float(aw),ssaw=float(win),ctw=float(win),tw=float(win),np=float(win-paid),tb=float(paid),tbb=float(paid),
                cwc=(prev['cwc'] if free else 0)+1 if win else 0,pcwc=int(bool(win) and not free),
                gwt=sum(win>=stake*n for n in (5,20,35,50)) or -1,
                it=False,imw=False,wid=0,wk='0_C',wt='C',pf=1,crtw=0,ocr=None,mr=None)


def preflight(directory,manifest,info,steps,split,output):
    """执行当前同窗、本版的严格回合核对。新局引擎和第二份独立奖励样本另行验收。"""
    from compile_engine import round_totals
    from symbol_ways import audit_step
    output.update(matched_family="ninja-samurai-twenty-lines",partial_rule="原版二十条支付线、忍者倍率、武侍整轴 Wild 与队首角色结算")
    require(info.get("mxl")==20 and info.get("wt")=={"mw":5,"bw":20,"mgw":35,"smgw":50},"原版注线数或奖级与本版不符")
    blobs={}
    for name,digest in SOURCE.items():
        matches=[v for v in manifest['assets'] if v['path']==name and v['source_sha256']==digest]
        if not matches:
            raise CaptureGap("请补齐忍者 vs 武侍当前版本的原始文件 "+name)
        blobs[name]=(directory/matches[0]['file']).read_bytes()
        if not any(r.get('sha256')==digest for r in output['rule_sources']):
            output['rule_sources'].append(dict(path=name,sha256=digest,role='ninja_samurai_original_rules'))
    rules=load_rules(blobs)
    output.update(paytable_symbols=len(rules[1]),fixed_rule_paths=len(rules[0]))
    prev=None
    inspected=[]
    features=Counter()
    for i,record in enumerate(steps):
        actual=calculate(rules,prev if record['st']!=1 else None,record)
        diffs=sorted(k for k in set(record)|set(actual) if k!="_wallet_ok" and actual.get(k)!=record.get(k))
        inspected.append(audit_step(i,split,record,actual['tw'],diffs))
        if diffs:
            raise RuleGap("本款第 "+str(i+1)+" 步原包与复算有差异："+'、'.join(diffs))
        if record["st"]==2 and record["nst"]==1:
            features["closed_free"]+=1
        if record["st"]==2:
            features["role_"+str(record["evt"])]+=1
        prev=actual if actual['nst']!=1 else None
    output.update(steps=inspected,captured_rounds=round_totals(inspected),verified_steps=len(inspected),
                  training_steps=split,holdout_steps=len(steps)-split,free_feature_check=dict(features))
    gaps=[]
    if not features["role_4"]:
        gaps.append("请从付费触发开始保留一整段含纯武侍免费步 evt=4 的奖励，记录其整轴 Wild、角色队列及最终回到付费。队首4升级为双角色5只核实双角色。")
    if features["closed_free"]<2:
        gaps.append("当前导航完整免费局 "+str(features["closed_free"])+" 段；请另取独立完整奖励验证角色、追加与结束的转换。")
    if gaps:
        output["preflight_gaps"]=gaps
        raise CaptureGap(" ".join(gaps))
    raise RuleGap("本款已核实现有原始回合。仍需正式 TypeScript 新局生成、奖励转换和原版浏览器验收。")
