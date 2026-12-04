"""核对本款已存回包的字段类型、格子范围与奖励计数。派彩另由模型复算。"""
from pg_json_fields import _number, _positions


def integer(n, low, high):
    return type(n) is int and low <= n <= high


def array(value, length, low, high):
    return isinstance(value,list) and len(value)==length and all(integer(n,low,high) for n in value)


def keys(value, expected):
    return isinstance(value,dict) and set(value)==set(expected.split())


def galactic_gems_bonus(value, si):
    """核对星旅淘金 v2 奖励触发及有奖续步；未见的结构留给证据检查。"""
    if value is None:
        return True
    if not (keys(value, 'aw ll m twbm') and keys(value['ll'], 'p pb csc cscb v vb')):
        return False
    life = value['ll']
    if not (all(integer(life[k], 0, 14) for k in ('p', 'pb'))
            and all(integer(life[k], 0, 2**31-1) for k in ('csc', 'cscb', 'v', 'vb'))
            and integer(value['m'], 0, 2**31-1)
            and all(_number(value[k]) and value[k] >= 0 for k in ('aw', 'twbm'))):
        return False
    mult, total, base_win = value['m'], value['aw'], value['twbm']
    if mult == 0:
        return si.get('st') in (1, 4) and si.get('nst') in (1, 4) and not (total or base_win or any(life.values()))
    ways = si.get('wp')
    if not isinstance(ways, dict) or not ways or not all(_positions(v, 25) for v in ways.values()):
        return False
    # 同一格可参与两组中奖组合，各组按原回包单独计入。
    symbols = sum(len(v) for v in ways.values())
    if (si.get('st'), si.get('nst')) == (4, 21):
        block = si.get('blk')
        if not isinstance(block, dict) or block.get('bp') != [] or not _positions(block.get('up'),25):
            return False
        return (mult == 1 and total == base_win == 0 and life['p'] == symbols - len(block['up'])
                and life['v'] == life['vb'] == 1 and life['pb'] == life['csc'] == life['cscb'] == 0)
    if (si.get('st'), si.get('nst')) not in ((21,22), (22,22)) or not _number(si.get('tw')):
        return False
    new_life, progress = divmod(life['pb'] + symbols, 15)
    return (mult >= 2 and base_win > 0 and abs(base_win * (mult - 1) - si['tw']) < 0.00001
            and total + 0.00001 >= si['tw'] and life['csc'] == symbols
            and life['p'] == progress and life['v'] == life['vb'] + new_life)


def valid_field(spec, value, size):
    if spec == 'reel_true':
        return value is True
    if spec == 'reel_counter':
        return integer(value,0,2**31-1)
    if value is None:
        return spec not in ('reel_four_rows','reel_forest')
    if spec == 'reel_miner_board':
        return (keys(value,'cm cmb cv cvb') and all(
            isinstance(row,list) and len(row)==9 and all(
                type(n) is int and n in (-1,1,2,5) if key in ('cm','cmb')
                else _number(n) and (n==-1 or n>=0) for n in row)
            for key,row in value.items()))
    if spec == 'reel_miner_cells':
        return (isinstance(value,dict) and set(value)<={str(i) for i in range(9)}
                and all(row==[] for row in value.values()))
    if spec == 'reel_hood_balance':
        if not (keys(value,'ptl tl hwp pwp sc src wp ws') and keys(value['src'],'2 3')):
            return False
        scores = value['src']
        hits = value['hwp']
        return (all(integer(n,0,18) for n in scores.values()) and sum(scores.values())==18
                and integer(value['sc'],-9,9) and value['sc']==scores['2']-9
                and all(integer(value[k],0,5) for k in ('ptl','tl'))
                and (value['ws'] is None or integer(value['ws'],2,3))
                and all(value[k] is None or _number(value[k]) and 0<=value[k]<=100 for k in ('wp','pwp'))
                and (hits is None or keys(hits,'2 3') and all(_positions(group,size) for group in hits.values())))
    if spec == 'reel_hood_feature':
        return (keys(value,'qa ss ws') and _number(value['qa']) and value['qa']==0
                and integer(value['ws'],0,23) and value['ws'] in (0,23)
                and isinstance(value['ss'],dict) and bool(value['ss']) and set(value['ss'])<={'2','3'}
                and all(keys(hit,'g p cp') and integer(hit['g'],101,103) and integer(hit['p'],0,size-1)
                        and _number(hit['cp']) and hit['cp']>=0 for hit in value['ss'].values()))
    if spec == 'reel_shark_marks':
        # 规则只给出总倍率范围，各图标对应的档位按原包配对核对。
        observed = {15: (1, 2, 3), 16: (5, 8, 10, 15), 17: (20, 30)}
        return (isinstance(value,dict) and set(value)<={str(i) for i in range(size)}
                and all(keys(mark,'mv s') and integer(mark['s'],15,17) and integer(mark['mv'],1,50)
                        and mark['mv'] in observed[mark['s']]
                        for mark in value.values()))
    if spec in ('reel_symbol_counts','reel_symbol_amounts'):
        return (isinstance(value,dict) and bool(value) and set(value)<={str(i) for i in range(size)}
                and all(integer(n,1,size) if spec=='reel_symbol_counts' else _number(n) and n>=0
                        for n in value.values()))
    if spec == 'reel_gem_bonus':
        return (keys(value,'aw ll m twbm') and keys(value['ll'],'csc cscb p pb v vb')
                and all(integer(n,0,0) for n in value['ll'].values()) and integer(value['m'],0,0)
                and all(_number(value[k]) and value[k]==0 for k in ('aw','twbm')))
    if spec == 'reel_gift_award':
        return (isinstance(value,list) and len(value)==1 and keys(value[0],'aw cp cpm sfc tw')
                and all(_number(value[0][k]) and value[0][k]>=0 for k in ('aw','cp','tw'))
                and integer(value[0]['cpm'],4,4) and integer(value[0]['sfc'],1,3))
    if spec in ('reel_egypt_board','reel_egypt_positions'):
        columns = {'0','1','2','3'}
        return (isinstance(value,dict) and (set(value)==columns if spec=='reel_egypt_board' else set(value)<=columns) and all(
            array(column,4,0,11) if spec=='reel_egypt_board' else _positions(column,4)
            for column in value.values()))
    if spec == 'reel_gifts':
        return array(value,5,0,3)
    if spec == 'reel_gift_feature':
        return (isinstance(value,list) and len(value)==1 and keys(value[0],'fs it sfc')
                and integer(value[0]['fs'],0,1) and type(value[0]['it']) is bool and integer(value[0]['sfc'],1,3))
    if spec == 'reel_cell_groups':
        return isinstance(value,list) and len(value)<=size and all(_positions(col,size) for col in value)
    if spec == 'reel_circus_lines':
        return (isinstance(value,dict) and set(value)<={str(line) for line in range(1,26)} and all(
            keys(line,'wm wp') and integer(line['wm'],2,2) and _positions(line['wp'],size) for line in value.values()))
    if spec == 'reel_emperor_cells':
        return (isinstance(value,dict) and set(value)<={'2','3'} and all(isinstance(group,list)
                and 1<=len(group)<=2 and all(_positions(col,size) for col in group) for group in value.values()))
    if spec == 'reel_emperor_bonus':
        from emperors_favour import FREE_AWARDS
        return (keys(value,'aw s sc ts') and _number(value['aw']) and value['aw']>=0
                and integer(value['sc'],3,5) and type(value['ts']) is int
                and value['ts'] == FREE_AWARDS[value['sc']] and integer(value['s'],0,value['ts']))
    if spec == 'reel_dragons':
        return (isinstance(value,list) and 1<=len(value)<=2 and all(keys(v,'rn now') and
                integer(v['now'],1,3) for v in value) and _positions([v['rn'] for v in value],5))
    if spec == 'reel_dragon_free':
        if not (keys(value,'as aw kpdl s ts') and value['as'] is None and _number(value['aw'])
                and value['aw']>=0 and integer(value['s'],0,2) and integer(value['ts'],2,2)):
            return False
        step=value['kpdl']
        return (step is None or isinstance(step,list) and len(step)==1 and keys(step[0],'gkp skp')
                and _positions([step[0]['gkp'],step[0]['skp']],size))
    if spec == 'reel_sky_prize':
        return (keys(value,'ctw') and isinstance(value['ctw'],dict) and bool(value['ctw'])
                and set(value['ctw']) <= {'2','4','8'} and all(
                    isinstance(pairs,list) and len(pairs)==1 and isinstance(pairs[0],list)
                    and len(pairs[0])==2 and all(_number(n) and n>=0 for n in pairs[0])
                    for pairs in value['ctw'].values()))
    if spec in ('reel_four_rows','reel_previous_rows'):
        return array(value,5,4,4)
    if spec == 'reel_forest_counts':
        return array(value,5,1,24)
    if spec == 'reel_forest':
        return (keys(value,'afp ft') and (value['afp'] is None or _positions(value['afp'],5)) and isinstance(value['ft'],list)
                and len(value['ft'])==5 and all(array(col,8,0,3) and 1 not in col for col in value['ft']))
    extras={'reel_cleopatra':'rc','reel_bali':'','reel_frost':'absb bsb ewec we'}
    if spec not in extras or not keys(value,'ecrl ewp ewwp pr sr '+extras[spec]):
        return False
    if spec=='reel_frost' and (type(value['we']) is not bool or any(value[k] is not None for k in ('absb','bsb','ewec'))):
        return False
    return (array(value['ecrl'],4,0,12) and value['ewp'] is None and value['ewwp'] is None
            and integer(value['sr'],3,3) and ('rc' not in value or integer(value['rc'],0,0))
            and (value['pr'] is None or _positions(value['pr'],size)))
