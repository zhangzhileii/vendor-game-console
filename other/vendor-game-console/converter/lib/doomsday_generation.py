"""狂暴少女本地新局数学模型。只供转换验算，不签发原站回包或钱包流水。"""
from collections import Counter
from decimal import Decimal
from random import Random

from doomsday_audit import WHEELS, flags, money, require, wheel_end, observed_multiplier


def reels(training):
    """每轴只保留该轴三格和夹子标志的联合样本，不保留整盘或派彩。"""
    require(bool(training), '开发样本')
    return tuple(tuple((tuple(s['orl'][3*i:3*i+3]), s['grs'][i])
                       for s in training) for i in range(5))


def settle(board, clamps, cs, ml, table, choose):
    require(len(board) == 15 and all(type(v) is int and 2 <= v <= 8 for v in board), '新盘')
    require(flags(clamps, 5), '新盘夹子')
    unit = money(cs) * money(ml)
    require(money(cs) > 0 and money(ml) > 0 and money(ml) % 1 == 0, '新局投注')
    middle = board[1::3]
    hit = next(((symbol, n) for symbol, n in Counter(middle).items() if n >= 3), None)
    positions = []
    base = Decimal(0)
    if hit:
        symbol, n = hit
        positions = [3*i+1 for i, value in enumerate(middle) if value == symbol]
        base = unit * table[symbol-2][str(n)]
    level = sum(clamps)-3
    trace = []
    multiplier = 1
    if hit and level >= 0:
        while True:
            options = WHEELS[level] + (('up',) if level < 2 else ())
            landed = choose(level, options)
            require(landed == 'up' and level < 2 or
                    type(landed) is int and landed in WHEELS[level], '转盘落点')
            trace.append((level, landed))
            if landed != 'up':
                multiplier = landed
                break
            level += 1
    bet = unit*10
    total = base*multiplier
    require(total <= bet*5000, '最高派彩边界')
    return dict(board=list(board), clamps=list(clamps), positions=positions,
                route=trace, multiplier=multiplier, bet=bet, base=base,
                total=total, net=total-bet, maximum=total == bet*5000)


def generate(model, cs, ml, table, rng):
    columns = [rng.choice(column) for column in model]
    board = [v for cells, _ in columns for v in cells]
    return settle(board, [clamp for _, clamp in columns], cs, ml, table,
                  lambda level, options: rng.choice(options))


def compare_observed(step, table):
    # 用原包末级和倍率核对金额。升级路径由起止级推得，不用作真实落点证据。
    start = sum(step['grs'])-3
    end = wheel_end(step, start) if step['wp'] and start >= 0 else -1
    result = settle(step['orl'], step['grs'], step['cs'], step['ml'], table,
                    lambda level, options: 'up' if level < end else observed_multiplier(level, step['gmi']))
    trace = result['route']
    require((trace[-1][0] if trace else -1) == end, '末级')
    positions = [i for group in (step['wp'] or {}).values() for i in group]
    require(result['positions'] == positions and result['multiplier'] == step['gm'], '中奖位置或倍率')
    for calc, raw in [('bet','tb'), ('base','twbm'), ('total','tw'), ('net','np')]:
        require(result[calc] == money(step[raw]), '独立复算 '+raw)


def probe(training, holdout, table, draws=96):
    require(bool(holdout) and type(draws) is int and draws > 0, '留出样本和新局数')
    for step in holdout:
        compare_observed(step, table)
    model = reels(training)
    rng = Random(1827457)
    known = {tuple(s['orl']) for s in training}
    known.update(tuple(s['orl']) for s in holdout)
    novel = set()
    levels = Counter()
    wins = upgrades = 0
    for _ in range(draws):
        result = generate(model, training[0]['cs'], training[0]['ml'], table, rng)
        board = tuple(result['board'])
        if board not in known:
            novel.add(board)
        wins += int(result['total'] > 0)
        if result['route']:
            levels[result['route'][-1][0]] += 1
            upgrades += int(len(result['route']) > 1)
    return dict(draws=draws, distinct_unseen_boards=len(novel), wins=wins,
                wheels=[levels[i] for i in range(3)], upgrades=upgrades,
                compared_holdout=len(holdout), seed=1827457,
                scope='仅本地数学测试。按开发样本逐轴抽取三格和夹子，转盘选项等权用于覆盖分支。厂商权重、落点编号、完整协议和试玩未核实。')
