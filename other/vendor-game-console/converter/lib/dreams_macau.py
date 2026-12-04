'''澳门壕梦按转换前符号计奖，逐步验证黏性百搭剩余次数。'''
from symbol_ways import paytable
from ways_engine import columns, require_sample

FAMILY='macau-sticky-ways'
GAPS=['补位和升框权重为本地样本估算，购买免费局、再次触发和封顶尚待实录验收。']


def matches(identity,wording):
    return identity==('dreams-of-macau','v2') and all(v in wording for v in (
        'Sticky Wilds-on-the-Way','15 free spins','increased by 1','6-reel, 5-row','2 more free spins'))


def training_gaps(train):
    gaps=[]
    if not any(s['orl']!=s['rl'] for s in train):
        gaps.append('需金框中奖转百搭')
    if not any((s.get('rs') or {}).get('bweb') for s in train):
        gaps.append('需黏性百搭耗尽')
    if not any(s['st']>=21 and s['nst']==1 for s in train):
        gaps.append('需免费局结清')
    return gaps


def build(steps,info,tables,split):
    train=steps[:split]
    gaps=training_gaps(train)
    require_sample(not gaps,'。'.join(gaps))
    table = paytable(tables,range(2,13))
    pools = [[] for _ in range(6)]
    free_pools = [[] for _ in range(6)]
    tops, free_tops, refills, top_refill, upgrades = [], [], [[] for _ in range(6)], [], []
    for s in train:
        if s["st"] in (1,21):
            for i,col in enumerate(columns(s["orl"],s["esb"],5)):
                blocks = []
                for icon,key,cells in col:
                    fr = s["ebb"].get(key,{})
                    blocks.append([icon,len(cells),fr.get("bt",0),fr.get("ls",0)])
                (pools if s["st"]==1 else free_pools)[i].append(blocks)
            (tops if s["st"]==1 else free_tops).append(s["trl"])
        else:
            rs = s["rs"]
            for i,values in enumerate(rs["rns"]):
                refills[i].extend(values)
            top_refill.extend(rs["trns"])
            upgrades.extend(v["ns"] for v in rs["esst"].values() if v["ns"] > 1)
    require_sample(all(pools) and tops and all(refills) and top_refill and upgrades, "缺少组合格初盘、升框或掉落样本")

    require_sample(all(free_pools) and free_tops,'需免费初盘')
    return dict(schema=1,family=FAMILY,implementation='dreams_macau',width=6,height=5,base_bet=20,
                coins=info['cs'],levels=info['ml'],flags={k:train[0][k] for k in ('pf','wk','wt')},
                win_thresholds=[info['wt'][k] for k in ('mw','bw','mgw','smgw')],
                paytable=table,pools=pools,free_pools=free_pools,tops=tops,free_tops=free_tops,
                refills=refills,top_refill=top_refill,upgrades=upgrades,gaps=GAPS)


def compile_family(steps,gameinfo,tables,wording,split):
    from emitter import audit_native_steps
    model=build(steps,gameinfo,tables,split)
    return model,audit_native_steps(model,steps,split)
