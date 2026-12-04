"""按本款 v2 原盘面检查糖果、忍者和麒麟的特殊阶段传输字段。"""
from math import isfinite
from decimal import Decimal

from pg_cascade_fields import integer, positions


def amount(value):
    return type(value) in (float, int) and 0 <= value <= 1e12 and isfinite(value)


def amount_pair(value):
    return isinstance(value, list) and len(value) == 2 and all(map(amount, value))


def candy_neighbours(pos):
    col, row = divmod(pos, 6)
    return [c*6+r for c, r in ((col-1,row), (col+1,row), (col,row-1), (col,row+1)) if 0 <= c < 6 and 0 <= r < 6]


def candy_board(si):
    board = si.get('orl')
    if isinstance(board, list) and len(board) == 36 and all(type(n) is int and n in (1,2,3,4,5,6,7,8,9,10,100,1000) for n in board):
        return board
    return None


def candy_components(board):
    # 必须从特殊符号生成前的 orl 遍历。同色但互不相邻的连团各算一组。
    seen, hits = set(), {}
    for start, symbol in enumerate(board):
        if start in seen or not 2 <= symbol <= 9:
            continue
        group, pending = {start}, [start]
        while pending:
            for cell in candy_neighbours(pending.pop()):
                if cell not in group and board[cell] == symbol:
                    group.add(cell)
                    pending.append(cell)
        seen.update(group)
        if len(group) >= 4:
            hits.setdefault(str(symbol), []).append(group)
    return hits


def candy_clusters(value, si):
    wins, counts, amounts = si.get('wp'), si.get('wsc'), si.get('sw')
    if not all(isinstance(v, dict) and v for v in (value, wins, counts, amounts)):
        return False
    if not (set(value) == set(wins) == set(counts) == set(amounts)) or not set(value) <= {'4','5','6','7','8','9'}:
        return False
    board = candy_board(si)
    if board is None:
        return False
    hits = candy_components(board)
    marks = si.get('pwp') or {}
    if set(hits) != set(wins) or not isinstance(marks,dict) or not all(positions(v,36) for v in marks.values()):
        return False
    expected_board = list(board)
    expected_marks = {}
    for icon, item in value.items():
        count = counts[icon]
        if not (integer(count, 4, 36) and isinstance(item, dict) and set(item) == {'ctw','sp'}
                and amount(item['sp']) and isinstance(item['ctw'], dict) and set(item['ctw']) == {str(count)}):
            return False
        group = wins[icon]
        if not (isinstance(group, list) and len(group) == 1 and positions(group[0], 36) and len(group[0]) == count):
            return False
        # 现有原包确认了每种图标单组时的 ctw/wsc；同一图标多组仍要核对其汇总字段。
        if hits[icon] != [set(group[0])]:
            return False
        if count >= 5:
            special = '10' if count == 5 else ('100' if count == 6 else '1000')
            placed = hits[icon][0].intersection(marks.get(special, []))
            if len(placed) != 1:
                return False
            pos = placed.pop()
            expected_marks.setdefault(special,set()).add(pos)
            expected_board[pos] = int(special)
        awards = item['ctw'][str(count)]
        if not (amount_pair(awards) and amount_pair(amounts[icon]) and awards[1] == amounts[icon][1]):
            return False
        # 普通局一组一个赔率，ctw 的两项均为该组实付。限定已有倍率1的普通样本。
        if si.get('fs') is None and si.get('tgml') == 1 and (
                awards[0] != awards[1] or Decimal(str(amounts[icon][0])) * count != Decimal(str(awards[1]))):
            return False
    return expected_board == si.get('rl') and expected_marks == {k:set(v) for k,v in marks.items()}


def candy_prize(value, si):
    if not isinstance(value, dict) or set(value) != {'p','s','gml','wa','dp','pdp','ods'}:
        return False
    changed, result, by_symbol = value['p'], value['s'], value['pdp']
    if not (type(result) is int and result in (20,100,110,1000) and integer(value['gml'],1,1)
            and amount_pair(value['wa']) and positions(value['dp'],36) and value['dp']
            and (value['ods'] is None or positions(value['ods'],36))
            and isinstance(by_symbol,dict) and len(by_symbol) == 1 and set(by_symbol) <= {'10','100','110','1000'}
            and all(positions(cells,36) and cells for cells in by_symbol.values())):
        return False
    if not (isinstance(changed,dict) and len(changed) == 1):
        return False
    key, partners = next(iter(changed.items()))
    board = candy_board(si)
    if board is None or key not in {str(i) for i in range(36)} or (partners is not None and not positions(partners,36)):
        return False
    pos = int(key)
    specials = {i for i,s in enumerate(board) if s >= 10}
    if not specials or pos != min(specials) or candy_components(board):
        return False
    adjacent = specials.intersection(candy_neighbours(pos))
    if adjacent != set(partners or []) or result != board[pos] + sum(board[i] for i in adjacent):
        return False
    # 更大的连片会进入另一种原版玩法；这里只核对本款已见的单个或两个特殊符号。
    if any((specials.intersection(candy_neighbours(i)) - {pos} - adjacent) for i in adjacent):
        return False
    display = list(board)
    display[pos] = result
    code = '10' if result == 20 else str(result)
    if display != si.get('rl') or set(by_symbol) != {code}:
        return False
    distances = [(abs(i//6-pos//6),abs(i%6-pos%6)) for i in range(36)]
    if result == 20:
        masks = [{i for i,(x,y) in enumerate(distances) if min(x,y) == 0 or x == y}]
    elif result == 100:
        masks = [{i for i,(x,y) in enumerate(distances) if max(x,y) <= 1}]
    elif result == 110:
        masks = [{i for i,d in enumerate(distances) if d[axis] <= 1} for axis in (0,1)]
    else:
        selected = value['ods']
        if not selected or len(selected) != 1 or not integer(selected[0],2,9):
            return False
        masks = [{i for i,s in enumerate(board) if s == selected[0]}]
    covered = set(by_symbol[code])
    return ((result == 1000 or value['ods'] is None) and covered in masks
            and set(value['dp']) == {i for i in covered if 2 <= board[i] <= 9})


def cleopatra_field(spec, value, si):
    board = si['rl']
    if spec == 'cleopatra_trigger':
        return (value is False or (value is True and si.get('st') == 4 and si.get('nst') == 3
                and board.count(1) == 3 and si.get('fs') == {'fsm':1,'as':0,'s':10,'aw':0,'ts':10}))
    if value is None:
        return spec != 'cleopatra_free' or si.get('ifsg') is False
    if spec == 'cleopatra_free':
        return (isinstance(value,dict) and set(value) == {'fsm','as','s','aw','ts'} and si.get('ifsg') is True
                and si.get('st') == 4 and si.get('nst') == 3 and board.count(1) == 3
                and all(integer(value[k],n,n) for k,n in (('fsm',1),('as',0),('s',10),('ts',10)))
                and amount(value['aw']) and value['aw'] == 0)
    if spec == 'cleopatra_wins':
        wins, counts = si.get('wp'), si.get('sc')
        return (isinstance(value,dict) and bool(value) and isinstance(wins,dict) and isinstance(counts,dict)
                and set(value) == set(wins) == set(counts) and set(value) <= {str(i) for i in range(3,13)}
                and all(amount(n) and positions(wins[k],len(board)) and type(counts[k]) is int
                    and len(wins[k]) == counts[k] and all(board[p] in (0,int(k)) for p in wins[k])
                    for k,n in value.items()))
    if spec == 'cleopatra_column':
        if not (isinstance(value,dict) and set(value) == {'rc','sr','ewp','pr','ecrl','ewwp'}
                and integer(value['rc'],0,0) and value['ecrl'] == board[-4:]
                and isinstance(value['ecrl'],list) and all(integer(n,0,12) for n in value['ecrl']) and value['ewwp'] is None
                and (value['pr'] is None or positions(value['pr'],len(board)))):
            return False
        sr, marks = value['sr'], value['ewp']
        if type(sr) is not int:
            return False
        if sr == 3:
            return marks is None or (marks == {} and sr not in value['ecrl'])
        if sr not in (11,12) or not isinstance(marks,dict) or not set(marks) <= {str(sr)}:
            return False
        taken = [i for i in range(len(board)-4,len(board)) if board[i] == sr]
        return marks == ({str(sr):taken} if taken else {})
    raise ValueError('未登记的艳后之谜字段')


def ninja_reward(si):
    # evts 保留本步队首及后续角色，nevts 只含本步追加。原版允许无追加地结清。
    role, stage, following = si.get('evt'), si.get('st'), si.get('nst')
    queue, extra, free = si.get('evts'), si.get('nevts'), si.get('fs')
    if not integer(role,0,5) or not integer(stage,1,2) or not integer(following,1,2):
        return False
    if stage == 1 and following == 1:
        return role in (0,1,2) and free is None and queue is None and extra is None
    if not (isinstance(free,dict) and set(free) == {'s','as','ts','aw'} and amount(free['aw'])
            and all(type(free[k]) is int and free[k] >= 0 for k in ('s','as','ts'))
            and free['ts'] == 9 + free['as'] and isinstance(queue,list) and queue
            and all(type(n) is int and n in (3,4) for n in queue)):
        return False
    board = si['rl']
    flags = [v+2 for v in board if type(v) is int and v in (1,2)]
    if not (si.get('sc') == len(flags) and all(i in range(3,12) for i,v in enumerate(board) if v in (1,2))):
        return False
    if stage == 1:
        return (following == 2 and role in (0,1,2) and len(flags) == 3
                and extra is None and free == {'s':0,'as':0,'ts':9,'aw':0}
                and sorted(queue) == sorted(flags*3))
    used, total = free['s'], free['ts']
    if not (1 <= used <= total and following == (1 if used == total else 2)
            and si.get('fstc') == {'2':used} and si.get('tb') == si.get('tbb') == 0
            and len(queue) == total-used+1 and role in (queue[0],5)
            and isinstance(extra,list) and all(type(n) is int for n in extra)
            and sorted(extra) == sorted(flags) and len(extra) <= free['as']
            and (not extra or queue[-len(extra):] == extra)):
        return False
    axes, multiplier = si.get('smri'), si.get('nm')
    if role in (3,5) and not (type(multiplier) is int and multiplier in (2,3,5)):
        return False
    if role == 4 and not integer(multiplier,0,0):
        return False
    if role == 3:
        return axes is None
    return (isinstance(axes,list) and 1 <= len(axes) <= 5 and all(integer(col,0,4) for col in axes)
            and len(set(axes)) == len(axes) and all(board[col*3:col*3+3] == [0,0,0] for col in axes))


def valid_field(spec, value, si):
    if spec in ('ninja_event','ninja_queue','ninja_extra'):
        return ninja_reward(si)
    if spec.startswith('cleopatra_'):
        return cleopatra_field(spec, value, si)
    if value is None:
        return True
    if spec == 'candy_clusters':
        return candy_clusters(value, si)
    if spec == 'candy_marks':
        return (isinstance(value,dict) and bool(value) and set(value) <= {'10','100','1000'} and all(
            positions(cells,36) and cells and all(si['rl'][p] == int(key) for p in cells)
            for key,cells in value.items()))
    if spec == 'candy_columns':
        if not (si.get('st') == 4 and isinstance(value,dict) and bool(value)
                and set(value) <= {str(i) for i in range(6)} and all(
                    isinstance(col,list) and 1 <= len(col) <= 6 and all(integer(s,1,9) for s in col)
                    for col in value.values())):
            return False
        if si.get('fs') is not None:
            return True
        board = candy_board(si)
        if board is None:
            return False
        for key, incoming in value.items():
            start = int(key)*6
            # 未激活的特殊符号原位保留，新糖从其余格的列顶依序进入。
            movable = [symbol for symbol in board[start:start+6] if symbol < 10]
            if movable[:len(incoming)] != incoming:
                return False
        return True
    if spec == 'candy_prize':
        return si.get('st') == 4 and candy_prize(value, si)
    if spec == 'qilin_scatter_marks':
        cells = {str(p) for p,symbol in enumerate(si['rl']) if symbol == 1}
        return (isinstance(value,dict) and len(value) == si.get('sc') and bool(value)
                and set(value) == cells and all(integer(n,0,3) for n in value.values())
                and (max(value.values()) <= 1 or sorted(value.values()) == [0,1,2,3]))
    raise ValueError('未登记该游戏的特殊阶段字段')
