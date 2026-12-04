"""发财鱼虾蟹原盘复算，仅覆盖已核对的英文规则版本。"""
from decimal import Decimal
from math import prod

from symbol_ways import audit_step, decimal, require


COLUMNS = ((0,4),(4,9),(9,14),(14,19),(19,24),(24,28))
RULES = '1d130c694768e592bcb855c6ff6812e8dbb4f562d3b38107ab544b0f5f9cdde0'
PAYTABLE = 'dae6c1bacce42ac60e799a24bbe40ab7e92ec86e62417b7f9bab41802b433b1d'


def score(board, rates, unit):
    require(len(board)==28 and all(type(x) is int and 0<=x<=11 for x in board),
            '发财鱼虾蟹盘面尺寸或符号已变化')
    require(not all(0 in board[a:b] for a,b in COLUMNS[:3]),
            '前三列均含 Wild，须核对纯 Wild 与普通组合的派彩取舍')
    positions,ways,pays,wins={},{},{},{}
    for symbol in range(2,12):
        hits=[]
        for a,b in COLUMNS:
            cells=[i for i in range(a,b) if board[i] in (0,symbol)]
            if not cells:
                break
            hits.append(cells)
        if len(hits)<3:
            continue
        key=str(symbol)
        positions[key]=[i for col in hits for i in col]
        ways[key]=prod(map(len,hits))
        pays[key]=rates[symbol][str(len(hits))]
        wins[key]=unit*ways[key]*decimal(pays[key])
    return positions,ways,pays,wins


def audit(steps, split, rates, sources):
    require(any(x.get('rules') and x.get('sha256')==RULES for x in sources)
            and any(x.get('paytable') and x.get('sha256')==PAYTABLE for x in sources),
            '发财鱼虾蟹规则或符号表版本变化，须重新核对图标顺序')
    require(set(rates)=={0,*range(2,12)} and all(set(row)==set('3456') for row in rates.values()),
            '发财鱼虾蟹原版三至六连赔付表不完整')
    result=[]
    state=1
    previous=None
    for i,x in enumerate(steps):
        board=x['rl']
        bad=[]
        if state==1:
            unit=decimal(x['cs'])*decimal(x['ml'])
            stake=(x['cs'],x['ml'])
            multiplier=1
            lives=turns=0
            award=bonus=Decimal(0)
        require((x['cs'],x['ml'])==stake and x['st']==state,'下注档或续局状态中断')
        wp,ways,pays,wins=score(board,rates,unit)
        cells={pos for group in wp.values() for pos in group}
        if state in (4,22):
            incoming=(x.get('rs') or {}).get('rns')
            require(isinstance(incoming,list) and len(incoming)==6,'连消缺少六列补位')
            for col,(a,b) in enumerate(COLUMNS):
                retained=[previous[j] for j in range(a,b) if j not in removed]
                if (incoming[col] or [])+retained!=board[a:b]:
                    bad.append('补位'+str(col+1))
        base=sum(wins.values(),Decimal(0))
        amount=base*multiplier
        award+=amount
        scatters=board.count(1)
        if state in (21,22):
            turns+=int(state==21)
            lives=3 if amount else lives-int(state==21)
            bonus+=amount
            following=22 if amount else 21 if lives else 1
        elif amount:
            following=4
        elif scatters>=3:
            require(scatters==3,'仍需四或五枚免费符号触发的实录')
            lives=3
            following=21
        else:
            following=1
        free=dict(ts=3,s=lives,tsc=turns,aw=float(bonus)) if state in (21,22) or following==21 else None
        fields=dict(wp=wp or None,snww=ways or None,rwsp=pays or None,
                    lw={k:float(v) for k,v in wins.items()} or None,gm=multiplier,
                    btw=float(base),tw=float(amount),aw=float(award),sc=scatters,
                    tb=float(unit*20 if state==1 else 0),nst=following,fs=free)
        bad.extend(k for k,v in fields.items() if x.get(k)!=v)
        for key in ('ptbr','wpl'):
            if set(x.get(key) or [])!=cells:
                bad.append(key)
        result.append(audit_step(i,split,x,amount,bad))
        previous,removed=board,cells
        multiplier=1 if following==21 and not turns else multiplier+int(bool(amount))
        state=following
    require(state==1,'末局仍有连消或免费次数，需等到返回普通局')
    return result
