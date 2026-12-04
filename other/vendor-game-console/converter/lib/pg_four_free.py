"""按各款 v2 原包核对免费奖励的阶段、盘面与结算字段。"""
import math


def amount(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1e12


def integer_list(items, length):
    return isinstance(items, list) and len(items) == length and all(type(n) is int for n in items)


def love_reels(value):
    return isinstance(value, list) and len(value) == 3 and all(
        isinstance(row, dict) and set(row) == {'gs', 'm', 'isw'} and
        type(row['gs']) is int and row['gs'] == col and type(row['isw']) is bool and
        type(row['m']) is int and 1 <= row['m'] <= 6 for col, row in enumerate(value, 2))


def circus(value, state):
    counters = 'fsn fss fsni fssa fsts fsml fsmli fsas'.split()
    if (set(value) != set(counters + ['fsns', 'fsaw', 'fsmls', 'fsias']) or
            any(type(value[k]) is not int for k in counters) or
            type(value['fsias']) is not bool or not amount(value['fsaw']) or
            not integer_list(value['fsns'], 3) or sorted(value['fsns']) != [8, 12, 20] or
            not 0 <= value['fsni'] < 3 or value['fsn'] != value['fsns'][value['fsni']] or
            value['fssa'] != 0 or value['fsas'] != 0):
        return False
    if state == (31, 32):
        return (value['fsmls'] is None and value['fsaw'] == 0 and
                value['fss'] == value['fsts'] == value['fsml'] == value['fsmli'] == 0)
    if (not integer_list(value['fsmls'], 3) or sorted(value['fsmls']) != [2, 5, 12] or
            value['fsts'] != value['fsn'] or not 0 <= value['fsmli'] < 3 or
            value['fsml'] != value['fsmls'][value['fsmli']]):
        return False
    if state == (32, 2):
        return value['fss'] == value['fsts'] and value['fsaw'] == 0
    return (state == (2, 2) and 0 < value['fss'] < value['fsts']) or (state == (2, 1) and value['fss'] == 0)


def leprechaun(value, si):
    state = (si['st'], si['nst'])
    if value is None:
        return state in ((1, 1), (1, 4), (4, 4), (4, 1))
    if (not isinstance(value, dict) or set(value) != {'s','aw','lwa','nosa','m','nm','ts'} or
            any(type(value[k]) is not int for k in ('s','nosa','m','nm','ts')) or
            not amount(value['aw']) or not amount(value['lwa']) or
            value['ts'] not in range(15, 16 + 2 * (len(si['rl']) - 4), 2) or
            not 0 <= value['s'] <= value['ts'] or value['m'] < 1 or
            si.get('tb') != 0 or not amount(si.get('tw'))):
        return False
    if state == (4, 21):
        # 原规则规定四个 Scatter 给 15 次，每多一个增加 2 次。
        scatters = si['rl'].count(1)
        return (scatters >= 4 and value['ts'] == 15 + 2 * (scatters - 4) and
                value['s'] == value['nosa'] == value['ts'] and value['m'] == value['nm'] == 1 and
                value['aw'] == value['lwa'] == si['tw'] == 0)
    if (state not in ((21,21), (21,22), (22,22), (22,21), (21,1)) or
            value['nosa'] != 0 or (state[1] == 1) != (value['s'] == 0) or
            value['s'] >= value['ts']):
        return False
    cascade = state[1] == 22
    return ((value['lwa'] > 0) == cascade and value['nm'] == value['m'] + int(cascade) and
            math.isclose(value['lwa'] * value['m'], si['tw'], rel_tol=0, abs_tol=0.00001) and
            value['aw'] >= si['tw'])


def free_value(spec, value, si):
    state = (si['st'], si['nst'])
    if spec == 'leprechaun_free':
        return leprechaun(value, si)
    if value is None:
        return state == (1, 1) or spec == 'circus_free' and state == (1, 31)
    if not isinstance(value, dict):
        return False
    if spec == 'circus_free':
        return circus(value, state)
    if state not in ((1, 2), (2, 2), (2, 1)):
        return False
    counters, arrays = {
        'phoenix_free': (('as', 's', 'ts', 'gmli', 'gml', 'ngml'), ()),
        'jewels_free': (('as', 's', 'ts', 'bs'), ('csw', 'sw')),
        'love_free': (('nosa', 's', 'ts'), ('gm',)),
    }[spec]
    if (set(value) != {'aw', *counters, *arrays} or not amount(value['aw'])
            or any(type(value[k]) is not int for k in counters) or not 0 <= value['s'] <= value['ts']
            or (value['s'] == 0) != (state == (2, 1)) or state == (1, 2) and value['aw'] != 0):
        return False
    if spec == 'phoenix_free':
        if value['ts'] != 12 or value['as'] != 0 or value['gmli'] != 2:
            return False
        if state == (1, 2):
            return value['s'] == 12 and value['gml'] == value['ngml'] == 2
        return value['s'] < 12 and value['gml'] == 2 * (12 - value['s']) and value['ngml'] == value['gml'] + 2
    if spec == 'jewels_free':
        board, symbol = si['rl'], value['bs']
        cells, marks = value['csw'], value['sw']
        if not (len(board)==24 and 2<=symbol<=11 and value['ts']>=7 and
                isinstance(cells,list) and len(cells)<=16 and all(type(j) is int and 4<=j<20 for j in cells) and
                len(set(cells))==len(cells) and isinstance(marks,list) and len(marks)<=16 and
                all(amount(n) and n>0 for n in marks)):
            return False
        if state==(1,2):
            return (type(si.get('sp')) is int and (si['sp'],symbol) in ((8,8),(2,6)) and
                    3<=board.count(1)<=6 and value['s']==value['ts']==7 and
                    value['as']==0 and not cells and not marks)
        original=si.get('orl')
        if not isinstance(original,list) or len(original)!=24:
            return False
        expected=[j for j in range(4,20) if original[j]==symbol]
        return (not any(v==1 for v in board[4:20]) and value['as']==board.count(1) and
                value['ts']>=7+value['as'] and cells==expected and len(marks)==board[4:20].count(0) and
                board==[0 if j in expected else v for j,v in enumerate(original)])
    if not (10 <= value['ts'] <= 23 and value['nosa'] in (0, 1, 2) and love_reels(value['gm'])):
        return False
    return state != (1, 2) or (value['s'] == value['ts'] == 10 and value['nosa'] == 0 and
                              all(row['m'] == 1 and not row['isw'] for row in value['gm']))


def aztec_multiplier(value, si):
    state = (si['st'], si['nst'])
    current = si.get('gml')
    if type(value) is not int or type(current) is not int:
        return False
    reward = si.get('fs')
    if reward is None:
        return value == 1 and state in ((1,1), (1,4), (4,4), (4,1))
    if (not isinstance(reward,dict) or set(reward) != {'s','ts','as','aw','lwa'} or
            any(type(reward[k]) is not int for k in ('s','ts','as')) or
            reward['ts'] != 10 or not 0 <= reward['s'] <= 10 or reward['as'] != 0 or
            reward['lwa'] != 0 or not amount(reward['aw']) or not amount(si.get('tw'))):
        return False
    if state == (1,21):
        return (current == 1 and value == 2 and reward['s'] == 10 and reward['aw'] == 0
                and si.get('sc') == 4)
    if current not in range(2,15,2) or si.get('tb') != 0 or reward['aw'] < si['tw']:
        return False
    if state in ((21,22), (22,22)):
        return value == 2 and si['tw'] > 0
    if state in ((21,21), (22,21)):
        return value == current and reward['s'] > 0 and si['tw'] == 0
    return state == (22,1) and value == 1 and reward['s'] == 0 and si['tw'] == 0
