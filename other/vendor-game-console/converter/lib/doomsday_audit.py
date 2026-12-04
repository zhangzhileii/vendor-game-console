"""狂暴少女 v2 原局复算。按中间一行计奖，转盘落点仍取自原包。"""
from decimal import Decimal
from ways_engine import RuleGap


CELLS = (1, 4, 7, 10, 13)
WHEELS = ((2, 3, 5, 10), (10, 15, 20, 30), (30, 50, 80, 100))
# 仅登记同版原局实际出现的末级、编号和倍率。不同颜色的相同编号可以对应不同倍率。
OBSERVED_STOPS = ({0: 2, 1: 3, 2: 5, 3: 2, 5: 2, 6: 5, 7: 3, 8: 2},
                  {0: 10, 2: 15, 4: 15, 5: 20, 6: 10}, {3: 30})


def observed_multiplier(level, marker):
    require(type(level) is int and 0 <= level < len(OBSERVED_STOPS) and type(marker) is int,
            '转盘等级或编号类型')
    value = OBSERVED_STOPS[level].get(marker)
    require(value is not None, f'第{level+1}级编号{marker}缺原局对应倍率')
    return value


RULES = 'f64e75517adf5bb2cd05ba4b8c61b407f38c3557409ec55e493b57a08c9eab99'
TABLE = '63c14007d410cec4fe7ee56baab036a89b55a9ebe46d90ab3474bba46dd01cb1'


def require(ok, field):
    if not ok:
        raise RuleGap('狂暴少女原局核对失败，检查' + field)


def money(value):
    require(type(value) in (int, float, Decimal), '金额类型')
    n = Decimal(str(value))
    require(n.is_finite(), '金额范围')
    return n


def flags(value, size):
    return isinstance(value, list) and len(value) == size and all(type(v) is bool for v in value)


def exact(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(exact(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(exact(a, b) for a, b in zip(actual, expected))
    return actual == expected


def wheel_end(x, start):
    active = x.get('iwa')
    # 部分精简回包只报告触发和最终倍率。仅在规则能唯一确定末级时推断，保留原包缺字段的事实。
    if ('iwa' not in x and x.get('ist') is True and x.get('itw') is False
            and x.get('irs') is False and type(x.get('rc')) is int and x['rc'] == 0):
        possible = [i for i in range(start, 3) if x['gm'] in WHEELS[i]]
        require(len(possible) == 1, '缺少转盘轨迹且无法唯一确定末级')
        return possible[0]
    require(flags(active, 3), '转盘轨迹')
    end = sum(active) - 1
    require(active == [i <= end for i in range(3)] and start <= end < 3, '转盘升级顺序')
    return end


def check_step(x, table):
    require(type(x.get('st')) is int and type(x.get('nst')) is int and
            x['st'] == x['nst'] == 1 and x.get('fs') is None, '普通局起止状态')
    board = x['orl']
    require(isinstance(board, list) and len(board) == 15 and
            all(type(v) is int and 2 <= v <= 8 for v in board) and exact(x['rl'], board), '盘面')
    unit = money(x['cs']) * money(x['ml'])
    require(unit > 0 and money(x['tb']) == money(x['tbb']) == unit * 10, '投注')
    hits = {}
    for i in CELLS:
        hits.setdefault(str(board[i]), []).append(i)
    wins = {k: v for k, v in hits.items() if len(v) >= 3}
    counts = {k: len(v) for k, v in wins.items()}
    rates = {k: table[int(k)-2][str(n)] for k, n in counts.items()}
    positions = [i for cells in wins.values() for i in cells]
    # 另一种原包带 ist/itw/irs/rc，没有 sw，未中奖时还省略 sc 和 wpl。
    compact = (type(x.get('ist')) is bool and x.get('itw') is False and
               x.get('irs') is False and type(x.get('rc')) is int and x['rc'] == 0)
    for key, expected in [('wp', wins), ('wpl', positions), ('sc', counts), ('rwsp', rates)]:
        if compact and not wins and key in ('wpl', 'sc') and key not in x:
            continue
        require(exact(x[key], expected or None), key)
    awards = {k: unit * rate for k, rate in rates.items()}
    require((compact and 'sw' not in x) or (x['sw'] is None and not awards) or
            (bool(awards) and isinstance(x['sw'], dict) and
             {k: money(v) for k, v in x['sw'].items()} == awards), '符号派彩')
    require(flags(x['grs'], 5), '夹子位置')
    start = max(-1, sum(x['grs']) - 3) if wins else -1
    active = x.get('iwa')
    multiplier = x['gm']
    require(type(multiplier) is int and type(x['gmi']) is int, '倍率或落点标记')
    if compact:
        require(x['ist'] == (start >= 0), '转盘触发标记')
    if start < 0:
        # 旧版未触发时可以省略 iwa，仍须核对倍率和落点标记。
        require(active is None or (flags(active, 3) and not any(active)), '未触发转盘')
        require(multiplier == 1 and x['gmi'] == 0, '未触发倍率')
        end = -1
    else:
        end = wheel_end(x, start)
        require(multiplier in WHEELS[end], '最终转盘倍率')
        require(multiplier == observed_multiplier(end, x['gmi']), '同级落点与原局倍率不符')
    base = sum(awards.values(), Decimal(0))
    total = base * multiplier
    require(money(x['twbm']) == base, '倍率前派彩')
    for key in ('tw', 'ctw', 'aw', 'ssaw'):
        require(money(x[key]) == total, key)
    require(money(x['np']) == total - unit * 10, '净额')
    return bool(wins), start, end


def audit(steps, table):
    require(steps and len(table) == 7 and all(set(t) == {'3','4','5'} and
            all(type(v) is int and v > 0 for v in t.values()) for t in table), '样本和赔付表')
    wins = upgrades = inferred = 0
    wheels = [0, 0, 0]
    stops = {}
    for index, step in enumerate(steps, 1):
        try:
            won, start, end = check_step(step, table)
        except (RuleGap, KeyError, TypeError, ValueError, ArithmeticError) as exc:
            raise RuleGap(f'狂暴少女第 {index} 局未通过，{exc}') from exc
        wins += int(won)
        upgrades += int(end > start)
        if end >= 0:
            inferred += int('iwa' not in step)
            wheels[end] += 1
            key = (end + 1, step['gmi'])
            item = stops.setdefault(key, dict(level=key[0], marker=key[1], multiplier=step['gm'],
                                              count=0, explicit_trace=0, first_step=index))
            item['count'] += 1
            item['explicit_trace'] += int('iwa' in step)
    return dict(steps=len(steps), wins=wins, losses=len(steps)-wins,
                observed_stops=[stops[k] for k in sorted(stops)],
                final_wheels=wheels, upgraded_rounds=upgrades, inferred_final_wheels=inferred)


def verify(output, steps, split, tables, sources):
    require({r['sha256'] for r in sources if r.get('rules')} == {RULES} and
            {r['sha256'] for r in sources if r.get('paytable')} == {TABLE} and
            tables and all(t == tables[0] for t in tables), '原版规则和赔付表版本')
    training = audit(steps[:split], tables[0])
    holdout = audit(steps[split:], tables[0])
    output['doomsday_observed_audit'] = dict(training=training, holdout=holdout,
        scope='按本款已观察的末级和编号复算倍率及派彩。未证实全部落点或抽取概率。')
    from doomsday_generation import probe
    output['doomsday_generation_probe'] = probe(steps[:split], steps[split:], tables[0])
    output.update(verified_steps=len(steps), training_steps=split, holdout_steps=len(steps)-split)
    if (holdout['wins'] and holdout['losses'] and output.get('holdout_paid_steps')
            and output.get('holdout_zero_steps') and not output.get('preflight_gaps')):
        output['failure_code'] = 'verified_payout_missing_generator'
    raise RuleGap('狂暴少女已按中间一行和原版赔付表复算。已测试本地新盘、夹子和转盘计奖。仍缺转盘落点编号对应关系、完整新局协议和原版试玩验证。')
