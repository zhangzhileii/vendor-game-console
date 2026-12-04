"""角斗士荣耀本地新局实验。只生成计奖核心字段，未接入钱包或正式试玩。"""
from collections import defaultdict, Counter
from decimal import Decimal
from random import Random

from gladiator_audit import COLUMNS, amount, audit, require, score
from ways_engine import RuleGap


def generate(table, cs, ml, draw, reveal):
    """输入仅限新符号和新倍率。独立推导落位、连消、免费次数及每步结算。"""
    unit = amount(cs) * ml
    require(unit.is_finite() and unit > 0, '下注单位')
    total = free = Decimal(0)
    remaining = carried = 0
    state = 1
    steps = []
    transitions = Counter()
    while len(steps) < 512:
        refill, moved, multipliers = {}, {}, {}
        falling = state in (4, 22)
        if not falling:
            pool = Decimal(0)
            if state == 21:
                remaining -= 1
        board = []
        for col, (start, end) in enumerate(COLUMNS):
            survivors = [i for i in range(start, end) if i not in removed] if falling else []
            count = end - start - len(survivors)
            fresh = list(draw(state, col, count))
            require(len(fresh) == count and all(type(s) is int and 0 <= s <= 12 for s in fresh), '新增符号')
            require(col not in (0, 4) or 0 not in fresh, '外列百搭')
            if falling and count:
                refill[str(col)] = fresh
            board.extend(fresh)
            for old in survivors:
                pos = len(board)
                if previous[old] == 20:
                    multipliers[str(pos)] = previous_wm[str(old)]
                    if pos != old:
                        moved[str(old)] = pos
                board.append(previous[old])
        wp, ways, rates, pays = score(board, unit, table)
        # 按中奖符号编号依次列出位置。多个符号共用的百搭只在首次命中时出现。
        hits = list(dict.fromkeys(i for key in sorted(wp,key=int) for i in wp[key]))
        removed = [i for i in hits if board[i] != 0]
        previous = list(board)
        for i in hits:
            if board[i] == 0:
                value = reveal(i)
                require(type(value) is int and value in (2, 3, 5), '揭示倍率')
                previous[i] = 20
                multipliers[str(i)] = value
        previous_wm = multipliers
        gm = carried + sum(multipliers.values())
        cash = sum(pays.values(), Decimal(0))
        pool += cash
        paid = Decimal(0) if wp else pool * (gm if multipliers else 1)
        total += paid
        require(total < 5000 * unit * 20, '封顶结算缺原局')
        sc = board.count(1)
        bonus = state in (21, 22)
        if bonus:
            free += paid
        if wp:
            nxt = 22 if bonus else 4
        else:
            if sc >= 3:
                require(not bonus and sc == 3, '加局或额外 Scatter 缺原局')
                remaining = 10
            carried = gm if bonus else 0
            nxt = 21 if remaining else 1
        fs = dict(s=remaining, ts=10, aw=free, ssaw=pool if bonus else 0, **{'as': 0}) if bonus or remaining else None
        bet = unit * 20 if state == 1 else Decimal(0)
        if state != 1:
            transitions[str(state)] += 1
        steps.append(dict(st=state, nst=nxt, cs=cs, ml=ml, tb=bet, tbb=bet, orl=board, rl=previous,
                          np=paid-bet, fstc=dict(transitions) or None, ge=[2 if nxt==21 else 1,11],
                          cwc=int(paid>0), pcwc=int(bonus and paid>0),
                          rns=refill, cwsp=moved, wm=multipliers, gm=gm, sc=sc, wp=wp, snww=ways,
                          rwsp=rates, lw=pays, ptbr=removed, wpl=hits, ctw=cash, actw=pool if wp else paid,
                          tw=paid, ssaw=paid, aw=total, fs=fs))
        if nxt == 1:
            return steps
        state = nxt
    raise RuleGap('角斗士荣耀新局未收束')


def derive(round_steps, table):
    """只取当步外部随机输入，比较推导出的状态和原局。"""
    require(bool(round_steps),'缺完整母局')
    cursor = -1

    def draw(state, col, count):
        nonlocal cursor
        if col == 0:
            cursor += 1
        require(cursor < len(round_steps), '原局提前结束')
        row = round_steps[cursor]
        if state in (4, 22):
            return (row.get('rns') or {}).get(str(col), [])
        a, b = COLUMNS[col]
        return row['orl'][a:b]

    first = round_steps[0]
    made = generate(table, first['cs'], first['ml'], draw, lambda i: (round_steps[cursor].get('wm') or {}).get(str(i)))
    require(len(made) == len(round_steps), '派彩链长度')
    for idx, (actual, original) in enumerate(zip(made, round_steps), 1):
        for key in ('st','nst','orl','rl','gm','sc','cs','ml','ge','cwc','pcwc','fstc'):
            require(key in original and actual[key] == original[key], f'{idx} 步 {key}')
        for key in ('wpl','ptbr'):
            require(key in original and actual[key] == ([] if original[key] is None else original[key]), f'{idx} 步 {key}')
        for key in ('wm','cwsp','wp','snww','rwsp','rns'):
            require(key in original and actual[key] == ({} if original[key] is None else original[key]), f'{idx} 步 {key}')
        for key in ('tb','tbb','ctw','actw','tw','ssaw','aw','np'):
            require(type(original.get(key)) in (int,float,Decimal) and actual[key] == amount(original[key]), f'{idx} 步 {key}')
        fs = original.get('fs') or {}
        require(bool(actual['fs']) == bool(fs), '免费状态')
        for key, value in (actual['fs'] or {}).items():
            require(key in fs, '缺免费 '+key)
            observed = amount(fs[key]) if key in ('ssaw','aw') else fs[key]
            require(value == observed, '免费 '+key)
    return len(made)


def probe(training, holdout, table, count=24):
    """仅从开发段统计分列符号和揭示倍率，不抽取历史回合。缺样及未覆盖分支分别记录。"""
    pools = defaultdict(list)
    reveals = []
    for step in training:
        state = step['st']
        for col, (a, b) in enumerate(COLUMNS):
            pools[state, col].extend(step['orl'][a:b] if state in (1,21) else (step.get('rns') or {}).get(str(col), []))
        reveals.extend(v for i,v in (step.get('wm') or {}).items() if step['orl'][int(i)] == 0)
    rng = Random(1572362)
    gaps = Counter()
    totals = Counter()
    def draw(state, col, n):
        if n and not pools[state,col]:
            raise RuleGap(f'缺状态 {state} 第 {col+1} 列符号')
        return [rng.choice(pools[state,col]) for _ in range(n)]
    def reveal(_):
        if not reveals:
            raise RuleGap('缺百搭揭示倍率')
        return rng.choice(reveals)
    for section, label, key in ((training,'开发','training_derived_steps'),(holdout,'留出','derived_steps')):
        require(bool(section), label+'段为空')
        start = 0
        for i, step in enumerate(section):
            if step['nst'] == 1:
                totals[key] += derive(section[start:i+1],table)
                start = i+1
        require(start == len(section), label+'末局未结')
    seen = {tuple(s['orl']) for s in training+holdout if s['st']==1}
    for _ in range(count):
        try:
            made = generate(table,training[0]['cs'],training[0]['ml'],draw,reveal)
        except RuleGap as exc:
            gaps[str(exc)] += 1
            continue
        totals.update(audit(made,table))
        totals['novel_openings'] += int(tuple(made[0]['orl']) not in seen)
        totals['cascades'] += sum(x['st'] in (4,22) for x in made)
        totals['with_multiplier'] += int(any(x['wm'] for x in made))
    return dict(attempts=count,counts=dict(totals),blocked=dict(gaps),
                scope='仅本地按开发段各列符号频次独立抽取。原站概率未知，未接入完整协议或试玩。')
