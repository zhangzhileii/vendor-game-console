"""金蛇招财按本款原版线图核算。重转结束时点仍取原包，不能用来生成新局。"""
from decimal import Decimal

from pg_json_fields import _snake_respin
from symbol_ways import audit_step, decimal, require


CELLS = (0, 1, 2, 4, 5, 6, 7, 8, 9, 10)


def settle(board, unit, terminal, lines, table):
    from original_payout_audit import fixed_lines
    fields = fixed_lines(board, lines, table, unit, 0)
    rates = fields["rwsp"]
    multiplier = 10 if terminal and rates and board[4:8] == [0]*4 else 0
    amount = unit * sum(rates.values()) * (multiplier or 1) if terminal else Decimal(0)
    expected = {k: v or None for k, v in fields.items()}
    expected.update(gm=multiplier, ifsw=bool(multiplier),
                    **dict.fromkeys(("ctw", "tw", "aw", "ssaw"), float(amount)))
    return expected, amount


def feature_board(symbol, cells):
    require(type(symbol) is int and 2 <= symbol <= 7, "金蛇招财选定符号无效")
    require(all(type(j) is int and j in CELLS for j in cells) and len(set(cells)) == len(cells),
            "金蛇招财新增位置越界或重复")
    board = [-1,-1,-1,99,-1,-1,-1,-1,-1,-1,-1,99]
    for j in cells:
        board[j] = 0 if 4 <= j <= 7 else symbol
    return board


def ordinary_columns(samples, table):
    """只从本款已结束的普通局取三列样本。保留出现次数，供离线试验。"""
    columns = ([], [], [])
    for step in samples:
        if step.get("st") != 1 or step.get("nst") != 1 or step.get("rcs") != 0 or step.get("ab"):
            continue
        board = step.get("rl")
        require(isinstance(board, list) and len(board) == 12 and board == step.get("orl")
                and board[3] == board[11] == 99
                and all(type(board[j]) is int and board[j] in table for j in CELLS),
                "金蛇招财普通列样本无效")
        for pool, segment in zip(columns, (board[:3], board[4:8], board[8:11])):
            pool.append(tuple(segment))
    require(columns[0], "金蛇招财没有可用的普通局列样本")
    return columns


def draw_ordinary(columns, rng, lines, table, cs, ml):
    """独立抽三列再算奖。未验证列间关联、原概率及特殊局触发，不接入正式发局。"""
    require(len(columns) == 3 and all(columns), "金蛇招财缺普通列")
    chosen = [rng.choice(pool) for pool in columns]
    require([len(col) for col in chosen] == [3, 4, 3], "金蛇招财列高不符")
    return generate_round(lines, table, cs, ml, [[v for col in chosen for v in col]])[0]


def settlement_fields(state, nxt, feature, multiplier, amount, unit):
    cost = 10 * unit if state == 1 else Decimal(0)
    event = 2 if nxt == 4 else (3 if feature or multiplier else 1)
    fields = dict(tbb=float(cost), np=float(amount-cost), ge=[event, 11],
                  itff=nxt == 4, irfs=False, itr=False)
    if feature:
        fields["it"] = state == 1
    return fields


def generate_round(lines, table, cs, ml, draws, *, symbol=None):
    """按说明页独立生成一局。输入普通盘十个符号或各步新占格，不读取原局奖额和结束标记。

    仅用于验证说明页假设。实录中存在新增格与结束标记不一致的反例，不接入正式发局。
    """
    unit = decimal(cs) * decimal(ml)
    require(decimal(cs) > 0 and type(ml) is int and ml > 0 and draws, "金蛇招财缺投注或抽取输入")
    feature = symbol is not None
    used = set()
    steps = []
    for n, draw in enumerate(draws):
        require(not steps or steps[-1]["nst"] == 4, "金蛇招财结算后仍有同局抽取")
        if feature:
            require(isinstance(draw, (tuple, list)) and (n or draw), "金蛇招财缺初盘或抽取格式错误")
            board = feature_board(symbol, [*used, *draw])
            require(symbol in table, "金蛇招财缺选定符号赔表")
            used.update(draw)
            more = bool(draw)
        else:
            require(len(draw) == len(CELLS) and all(type(v) is int and v in table for v in draw),
                    "金蛇招财普通盘抽取不符")
            board = list(draw[:3])+[99]+list(draw[3:])+[99]
            more = False
        fields, amount = settle(board, unit, not more, lines, table)
        fields.update(st=4 if n else 1, nst=4 if more else 1, rl=board, orl=board.copy(),
                      cs=cs, ml=ml, tb=0 if n else float(unit*10), itff=more, rcs=symbol or 0,
                      fstc={"4":n} if n else None, cwc=int(amount>0), pcwc=int(not n and amount>0))
        fields.update(settlement_fields(fields["st"], fields["nst"], feature, fields["gm"], amount, unit))
        steps.append(fields)
    require(steps and steps[-1]["nst"] == 1, "金蛇招财缺少无新增的结束步")
    return steps


def transition_report(checked):
    rows = [r for r in checked if "new_positions" in r]
    deviations = [dict(step=r["step"], sample=r["set"], added=r["new_positions"],
                       predicted=r["rules_next"], observed=r["next"]) for r in rows if r["rules_next"] != r["next"]]
    groups = {}
    for key, predicted in (("continued_without_addition", 1), ("ended_with_addition", 4)):
        subset = [d for d in deviations if d["predicted"] == predicted]
        groups[key] = dict(count=len(subset), first=next(iter(subset), None))
    return dict(respins=len(rows), conflicts=len(deviations), examples=deviations[:20], by_direction=groups,
                basis="按相邻盘新增格预测重转。派彩按实录结束步核算。预测冲突未解决前不可据此独立发局。")


def audit(steps, split, lines, table):
    count = 0
    checked = []
    prev = None
    for index, step in enumerate(steps):
        board = step["rl"]
        state, nxt = step["st"], step["nst"]
        require(state in (1, 4) and state == (prev["nst"] if prev else 1),
                "金蛇招财缺少连续重转起点或结束盘")
        require(len(board) == 12 and board[3] == board[11] == 99
                and step.get("orl") == board and not step.get("imw"),
                "金蛇招财原盘、空位或封顶结算需要核对")
        require(not step.get("ab"), "金蛇招财额外投注需对应的扣注和结算样本")
        unit = decimal(step["cs"]) * decimal(step["ml"])
        require(unit > 0 and decimal(step["tb"]) == (10 * unit if state == 1 else 0),
                "金蛇招财投注金额与十条线不符")
        if state == 4 or nxt == 4 or step.get("rcs"):
            require(_snake_respin(step), "金蛇招财重转盘的百搭列或选定符号不符")
        else:
            require(nxt == 1 and not step.get("itff") and
                    all(v in table for j, v in enumerate(board) if j not in (3, 11)),
                    "金蛇招财普通盘出现未知状态或符号")
        if state == 4:
            require(all(step[k] == prev[k] for k in ("cs", "ml", "rcs"))
                    and all(a == -1 or a == b for a, b in zip(prev["rl"], board)),
                    "金蛇招财重转中投注、选定符号或已固定格发生变化")
        count = count + 1 if state == 4 else 0
        expected, amount = settle(board, unit, nxt == 1, lines, table)
        expected.update(fstc={"4": count} if count else None, cwc=int(amount>0),
                        pcwc=int(state==1 and amount>0))
        expected.update(settlement_fields(state, nxt, bool(step.get("rcs")), expected["gm"], amount, unit))
        differences = [k for k, v in expected.items() if step.get(k) != v
                       or (isinstance(v, bool) and step.get(k) is not v)]
        row = audit_step(index, split, step, amount, differences)
        if state == 4:
            added = [j for j in CELLS if prev["rl"][j] == -1 and board[j] != -1]
            row.update(new_positions=added, rules_next=4 if added else 1)
        checked.append(row)
        prev = step
    require(not prev or prev["nst"] == 1, "金蛇招财最后一次重转尚未结清")
    return checked
