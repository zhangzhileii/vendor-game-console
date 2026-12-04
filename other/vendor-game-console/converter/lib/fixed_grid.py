"""从同版原文、图集和独立回合识别从左向右计奖的固定线普通局。"""
import json
import re

from capture_round_audit import fixed_line_coverage
from emitter import audit_native_steps
from fixed_grid_samples import collect
from fixed_summoning_lines import _paylines
from paytable_layouts import line_labels, symbol_layout
from symbol_ways import common_model
from ways_engine import CaptureGap, RuleGap

FAMILY = 'standard-fixed-lines'
LINE_FIELDS = ('st','nst','rl','cs','ml','tb','tw','wp','lw','rwsp')


def geometry(wording):
    shape=re.search(r'(\d+)[- ]reels?,?\s+(\d+)[- ]rows?',wording,re.I)
    count=re.search(r'(\d+)\s+(?:fixed\s+)?(?:bet\s+lines|pay\s*lines|winning\s+lines)\b',wording,re.I)
    if shape and count:
        width,height=map(int,shape.groups())
        if 2<=width<=10 and 2<=height<=12 and 1<=int(count[1])<=500:
            return width,height,int(count[1])


def mechanism(wording,fields):
    shape=geometry(wording)
    if shape:
        return f'{shape[0]} 列 × {shape[1]} 行、{shape[2]} 条中奖线'
    if re.search(r'bet lines?|pay\s*lines?',wording,re.I):
        return '按中奖线计奖'
    if re.search(r'cluster|adjacent symbols',wording,re.I):
        return '相邻图案成组计奖'
    if re.search(r'ways to win|winning ways',wording,re.I) or 'snww' in fields:
        return '按中奖路数计奖'
    if re.search(r'anywhere on (?:the )?reels',wording,re.I):
        return '可能按全盘图案数量计奖'
    return '尚未匹配到已支持的玩法'


def require(ok,why):
    if not ok:
        raise RuleGap(why)


def read_lines(directory,manifest,refs,shape):
    width,height,count=shape
    by_path={a['path']:a for a in manifest['assets']}
    pages=[json.loads((directory/by_path[r['path']]['file']).read_bytes())
           for r in refs if r.get('paytable') and r['path'] in by_path]
    panels=[part for page in pages for seg in page.get('data',[]) if isinstance(seg,dict)
            for part in seg.get('segment_content',[]) if isinstance(part,dict)]
    if not panels:
        raise CaptureGap('缺少可读取的原版赔付表正文，请打开赔付表并滚动到中奖线图。')
    tags=[part['content'] for part in panels if part.get('type')=='payline_segment']
    numbered = [line_labels(p) for p in panels if p.get("type")=="topdown_table"
                and p.get("id") in ("winning_bet_lines_img","payline_table")]
    if numbered:
        require(not tags and len(numbered)==1 and numbered[0], '线图编号缺失、重复或存在不同来源。')
        tags = numbered
    require(len(tags)==1 and isinstance(tags[0],list) and len(tags[0])==count and
            all(re.search(r'(\d+)$',str(tag)) and int(re.search(r'(\d+)$',str(tag))[1])==i
                for i,tag in enumerate(tags[0],1)),
            '已取得赔付表，线图编号或张数与原文不一致，需适配线图布局。')
    content=json.dumps(panels)
    require('WinFromLeftmost' in content and 'HighestWinIsPaid' in content,
            '已取得线图，计奖方向或同线多奖取舍仍需适配。')
    lines=_paylines(directory,manifest,width,height,count,sources=refs,labels=tags[0] if numbered else None)
    symbols=[]
    for part in panels:
        if part.get('id') not in ('symbol_payout_table','symbol_payout'):
            continue
        layout=symbol_layout(part)
        if numbered:
            require(layout and layout["kind"]=="counts", "已取得线图，需逐行核对符号与倍率。")
            symbols.append([part["content"][p["row"]-1] for p in layout["prices"]])
        elif part.get('id')=='symbol_payout_table':
            symbols.append(part['content'])
    require(len(symbols)==1 and symbols[0],'已取得原版线图，符号赔付表的排版需适配。')
    return lines,symbols[0]


def infer_table(chart,lines,training,aliases,excluded,*,wild_pays=True):
    # 枚举原表顺序对应的连续编号。只用建模批次排除歧义，留出盘面由 TypeScript 独立重算。
    ids={symbol for s in training for symbol in s['rl']}-set(aliases)-excluded
    require(ids and all(type(i) is int and 0<=i<=255 for i in ids),'原版符号编号结构需适配。')
    wins=[s for s in training if s.get('wp')]
    if not wins:
        raise CaptureGap('同版建模批次缺少有中奖位置的普通局，请补抓有派彩的完整回合。')
    candidates=[]
    for wild in sorted(ids):
        available=sorted(ids-{wild})
        size=len(chart)-int(wild_pays)
        normal=available if wild_pays else available[-size:]
        if not normal or len(normal)!=size or normal!=list(range(normal[0],normal[0]+size)):
            continue
        table=dict(zip([wild,*normal] if wild_pays else normal,chart))
        table.setdefault(wild,{})
        def matches():
            for s in wins:
                for key,cells in s['wp'].items():
                    if not key.isdigit() or not 1<=int(key)<=len(lines) or lines[int(key)-1][:len(cells)]!=cells:
                        return False
                    icons={aliases.get(s['rl'][p],s['rl'][p]) for p in cells}-{wild}
                    if len(icons)>1:
                        return False
                    icon=next(iter(icons),wild)
                    if table.get(icon,{}).get(str(len(cells)))!=(s.get('rwsp') or {}).get(key):
                        return False
            return True
        if matches():
            candidates.append((wild,table))
    if len(candidates)>1:
        raise CaptureGap('线图和赔率已识别。多种百搭编号都能解释当前中奖，请补抓百搭实际参与连线的中奖盘面。')
    require(candidates,'已读出线图和赔率，现有中奖与符号映射不符，需适配编号、替代或额外倍率。')
    return candidates[0]


def compile_base(directory,manifest,bundle,materials,groups,report,fixtures,wallet_reader):
    tables,wording,refs=materials
    width,height,count=geometry(wording)
    info=next(iter(bundle['game_info'].values()))
    report.update(matched_family=FAMILY,scope='base_lines',rule_sources=list(refs),
                  layout=dict(columns=width,rows=height,lines=count),issues=[])
    require(info.get('mxl')==count,'初始化投注线数与原文不一致，需核对额外下注规则。')
    if not any(r.get('paytable') for r in refs):
        if any(r.get('raw_symbol_sections') for r in refs):
            raise RuleGap('已保存符号赔付表正文，当前解析器还不能读取其中的倍率，请适配表格结构。')
        raise CaptureGap('未取得原版符号赔付表，请打开赔付表并保存正文和线图。')
    require(tables and all(t==tables[0] for t in tables),'已取得赔付表，赔率结构尚未适配或同版存在冲突。')
    lines,symbols=read_lines(directory,manifest,report['rule_sources'],(width,height,count))
    report['line_paths']=lines
    actions={}
    samples,split=collect(groups,bundle,report,wallet_reader,actions=actions)
    train=[item[3] for item in samples[:split]]
    holdout=[item[3] for item in samples[split:]]
    if not any(s['tw'] for s in holdout) or not any(not s['tw'] for s in holdout):
        raise CaptureGap('独立留出样本需同时包含普通中奖和零奖。请补抓缺少的回合。')
    require(all(len(si['rl'])==width*height and si.get('orl',si['rl'])==si['rl'] for _,_,_,si,_ in samples),
            '原盘与结算盘尺寸或符号不同，需要适配盘面变化。')
    aliases={}
    extra=set()
    battle=('BattleFeatureExplain' in wording and 'Mini Janken' in wording and 'reaches 18' in wording)
    report['battle']=battle
    if battle:
        for s in train:
            for key,cells in ((s.get('bf') or {}).get('hwp') or {}).items():
                for cell in cells:
                    icon=s['rl'][cell]
                    require(aliases.setdefault(icon,int(key))==int(key),'力量符号与基础符号的对应关系有冲突。')
            for value in ((s.get('sf') or {}).get('ss') or {}).values():
                extra.add(s['rl'][value['p']])
        require(set(aliases.values())=={2,3} and len(aliases)==2 and len(extra)==1,
                '力量符号或猜拳图标尚未唯一识别，需要核对原版符号映射。')
    icons=[str(row.get('icon','')).lower() for row in symbols]
    wild_pays='wild' in icons[0]
    # 有些原表仅列普通符号，百搭只作替代，须由原文和实际中奖位置共同支持。
    substitute_only=(not any('wild' in name for name in icons) and len(icons)==len(tables[0])
                     and re.search(r'wild symbol substitutes for all symbols except',wording,re.I))
    require(wild_pays or substitute_only,'已识别线图，百搭或特殊符号在赔付表中的位置需适配。')
    wild,table=infer_table(tables[0],lines,train,aliases,extra,wild_pays=wild_pays)
    if substitute_only:
        extra.update({v for s in train for v in s['rl']}-set(table))
    require(all(isinstance(v,int) and v in set(table)|set(aliases)|extra
                for _,_,_,si,_ in samples for v in si['rl']),'留出盘面出现未适配的符号。')
    normal=[s for s in train if s['nst']==1 and not s.get('sf') and not s.get('fs')]
    if not normal:
        raise CaptureGap('缺少可独立结算的普通局。')
    # 保留每轴真实连续符号，用独立种子组合新盘面。当前本地范围只生成可独立结算的普通局。
    reels=[[s['rl'][i:i+height] for s in normal] for i in range(0,width*height,height)]
    model=common_model(info,normal)
    model.update(family=FAMILY,implementation='fixed_grid',game=bundle['bootstrap_game'],base_bet=count,
                 width=width,height=height,lines=lines,paytable=table,wild=wild,aliases=aliases,
                 reels=reels,battle=battle,ge=normal[0].get('ge'),scope='base_lines',
                 local_weights='取同版普通局各轴样本重新组合，仅供本地普通局验证。原厂概率及未命中的符号映射待核实。')
    report['mapping']=dict(method='按原表顺序和建模中奖位置拟合，再独立复算留出批次',wild=wild,
                           aliases=aliases,paytable=table)
    by_number={g['number']:g for g in groups}
    by_sid={(n,s['sid']):s for _,n,_,s,_ in samples}
    if battle:
        from battle_rules import configure
        configure(model,wording,train,report)
    for _,number,index,si,ok in samples:
        require(all(k in si for k in LINE_FIELDS),'原版 Spin 缺少固定线计奖所需字段，需适配回包格式。')
        fixture={**{k:si[k] for k in LINE_FIELDS},'_wallet_ok':ok}
        if battle:
            from battle_rules import evidence
            row=by_number[number]['rows'][index-1]
            evidence(fixture,si,by_sid.get((number,row.get('action_id'))),actions.get((number,si['sid']),[]))
        fixtures.append(fixture)
    audit=audit_native_steps(model,fixtures,split)
    for row,(_,number,index,si,_) in zip(audit,samples):
        row.update(batch=number,input_row=index,archive_row=by_number[number]['rows'][index-1].get('archive_row'),
                   winning_lines=si['wp'],multipliers=si['rwsp'],line_amounts=si['lw'])
    differences=[a for a in audit if a['differences']]
    coverage=fixed_line_coverage(model,fixtures)
    report.update(steps=audit,training_steps=split,holdout_steps=len(holdout),
                  holdout_paid_steps=sum(s['tw']>0 for s in holdout),holdout_zero_steps=sum(s['tw']==0 for s in holdout),
                  checked_fields=['tb','wp','rwsp','lw','tw'],verified_steps=len(audit)-len(differences),
                  fixed_payline_coverage=coverage,line_awards=sum(coverage['payouts_by_path'].values()),
                  closed_base_spins=sum(s['nst']==1 for s in fixtures))
    if differences:
        report['failure_code']='payout_mismatch'
        first=differences[0]
        raise RuleGap(f"批次 {first['batch']} 第 {first['input_row']} 条回包的 {','.join(first['differences'])} 与独立计奖不符，请核对算法。")
    if report['open_rewards']:
        for chain in report['open_rewards']:
            action='猜拳奖励' if battle and chain['next']==32 else '奖励'
            report['issues'].append(dict(kind='needs_capture',reason=
                f"批次 {chain['batch']} 的{action}已记录 {chain['actions']} 次后续操作，仍停在状态 {chain['next']}。请补抓同一奖励从触发、操作到结算并返回普通盘面的全过程。"))
    if battle:
        sides={chain['side'] for chain in report['closed_rewards']}
        missing=[name for side,name in ((2,'小红帽'),(3,'狼')) if side not in sides]
        if missing:
            report['issues'].append(dict(kind='needs_capture',reason='缺少'+'、'.join(missing)+'的完整奖励回合。请记录到最后结算并返回普通盘面。'))
        if not report['mini_paid_steps']:
            report['issues'].append(dict(kind='needs_capture',reason='还没有小游戏附加奖金大于零的回包，请保存实际获奖和结算过程。'))
    if substitute_only or (not battle and any(s.get(k) is not None for s in train for k in ('ha','pha','bf','sf','bns','fs','gtf','evts'))):
        reason=f"已读出 {count} 条线，合并核对 {len(audit)} 个普通起点的线奖均吻合。特殊符号、跨局状态和奖励回包仍需适配，暂不能生成可连续游玩的版本。"
        report['issues'].append(dict(kind='needs_adapter',reason=reason))
        raise RuleGap(reason)
    report['issues'].append(dict(kind='needs_adapter',reason=(
        '已按规则实现力量、三次出拳、两方免费旋转和小游戏。原包跨局力量存在不连续，完整奖励与小游戏实付仍待核实。' if battle else
        '已识别固定线普通计奖，特殊状态、额外奖金和恢复仍需逐项核实并适配。')))
    report.update(status='partial',family=FAMILY,gaps=[v['reason'] for v in report['issues']])
    return model,report
