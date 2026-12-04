"""角斗士荣耀 v2 原盘计奖复算。倍率取自本步已揭示的符号，不生成盘面。"""
from decimal import Decimal
from math import prod
from ways_engine import RuleGap

def require(ok, field):
    if not ok:
        raise RuleGap('角斗士荣耀原盘复算不符，检查 '+field)

def amount(v):
    return Decimal(str(v))

COLUMNS=((0,3),(3,7),(7,12),(12,16),(16,19))

def score(board, unit, table):
    require(len(board)==19 and all(type(i) is int and (0<=i<=12 or i==20) for i in board),'orl')
    wins,ways,rates,pays={},{},{},{}
    for symbol in sorted(set(board[:3]) - {0,1,20}):
        hits=[]
        for a,b in COLUMNS:
            cells=[i for i in range(a,b) if board[i] in (0,symbol)]
            if not cells:
                break
            hits.append(cells)
        if len(hits)<3:
            continue
        k=str(symbol)
        wins[k]=sum(hits,[])
        ways[k]=prod(map(len,hits))
        rates[k]=table[symbol-2][str(len(hits))]
        pays[k]=unit*ways[k]*rates[k]
    return wins,ways,rates,pays

def audit(steps,table):
    try:
        return _audit(steps,table)
    except RuleGap:
        raise
    except (KeyError,TypeError,ValueError,AttributeError,ArithmeticError) as exc:
        raise RuleGap('角斗士荣耀原盘字段缺失或格式异常 '+str(exc)[:80]) from exc

def _audit(steps,table):
    require(len(table)==11 and all(set(t)=={'3','4','5'} and all(type(n) is int and n>0 for n in t.values()) for t in table),'赔付表')
    require(bool(steps),'没有完整回合')
    remaining=0
    total=free=pool=Decimal(0)
    multiplier=0
    expected=1
    rounds=bonus=0
    for index,x in enumerate(steps,1):
        st=x['st']
        def check(ok,key):
            require(ok,str(index)+' 步 '+key)
        check(st==expected,'st')
        if st==1:
            total=free=pool=Decimal(0)
            multiplier=0
            remaining=0
            rounds+=1
        if st==21:
            pool=Decimal(0)
            remaining-=1
            bonus+=1
        unit=amount(x['cs'])*x['ml']
        check(unit.is_finite() and unit>0,'下注单位')
        wins,ways,rates,pays=score(x['orl'],unit,table)
        if st in (4,22):
            board=[]
            moved={}
            carried={}
            refill=x['rns'] or {}
            check(set(refill)<=set(map(str,range(5))),'rns列号')
            for col,(a,b) in enumerate(COLUMNS):
                added=refill.get(str(col),[])
                keep=[i for i in range(a,b) if i not in removed]
                check(len(added)+len(keep)==b-a,'rns长度')
                board.extend(added)
                for i in keep:
                    if str(i) in last_wm:
                        carried[str(len(board))]=last_wm[str(i)]
                        if i!=len(board):
                            moved[str(i)]=len(board)
                    board.append(last_board[i])
            check(board==x['orl'],'补位盘面')
            check((x['cwsp'] or {})==moved,'cwsp')
        else:
            check(not x.get('rns') and not x.get('cwsp') and 20 not in x['orl'],'起始盘面')
            carried={}
        check((x['wp'] or {})==wins,'wp')
        check((x['snww'] or {})==ways,'snww')
        check((x['rwsp'] or {})==rates,'rwsp')
        check({k:amount(v) for k,v in (x['lw'] or {}).items()}==pays,'lw')
        cash=sum(pays.values(),Decimal(0))
        check(amount(x['ctw'])==cash,'ctw')
        pool+=cash
        wm=x.get('wm') or {}
        hits={i for cells in wins.values() for i in cells}
        transformed={i for i in hits if x['orl'][i]==0}
        removed=hits-transformed
        check(set(x.get('ptbr') or [])==removed and set(x.get('wpl') or [])==hits,'消除位置')
        check(set(wm)==set(carried)|set(map(str,transformed)) and all(wm[k]==v for k,v in carried.items())
              and all(type(v) is int and v in (2,3,5) for v in wm.values()),'wm')
        last_wm=wm
        last_board=[20 if i in transformed else s for i,s in enumerate(x['orl'])]
        check(last_board==x['rl'],'rl')
        sc=last_board.count(1)
        check(x['sc']==sc,'sc')
        if st in (1,4):
            trigger=not wins and sc>=3
            check(not trigger or sc==3,'尚未验证的触发')
            remaining=10 if trigger else 0
            nxt=4 if wins else 21 if trigger else 1
        else:
            nxt=22 if wins else 21 if remaining else 1
        check(nxt==x['nst'],'nst')
        check(amount(x['tb'])==amount(x['tbb'])==(20*unit if st==1 else 0),'tb')
        if st!=1:
            check(unit==base,'下注单位变化')
        base=unit
        if st in (1,21):
            prior=multiplier
        multiplier=prior+sum(wm.values())
        check(multiplier==x['gm'],'gm')
        paid=Decimal(0) if wins else pool*(multiplier if wm else 1)
        check(amount(x['tw'])==paid,'tw')
        check(amount(x['actw'])==(pool if wins else paid),'actw')
        check(amount(x['ssaw'])==paid,'ssaw')
        total+=paid
        check(amount(x['aw'])==total,'aw')
        if st in (21,22):
            free+=paid
            check(amount(x['fs']['aw'])==free and amount(x['fs']['ssaw'])==pool,'fs')
        if st in (21,22) or remaining:
            f=x['fs']
            check(f and f['s']==remaining and f['ts']==10 and f['as']==0 and amount(f['aw'])==free,'免费次数')
        else:
            check(not x.get('fs'),'额外免费状态')
        if st in (1,4) and nxt==21:
            multiplier=0
        expected=nxt
    check(expected==1,'末步未结清')
    return dict(rounds=rounds,steps=len(steps),free_spins=bonus)
