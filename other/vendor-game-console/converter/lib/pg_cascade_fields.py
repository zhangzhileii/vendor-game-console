"""六款 v2 游戏的掉落、组合格和续局传输结构。计奖和局间顺序由各款规则另行核对。"""


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def vector(value, check, limit, exact=False):
    return (isinstance(value, list) and (len(value) == limit if exact else len(value) <= limit)
            and all(check(v) for v in value))


def indexed(value, check, size):
    return (isinstance(value, dict) and set(value) <= {str(i) for i in range(size)}
            and all(check(v) for v in value.values()))


def positions(value, size):
    return vector(value, lambda i: integer(i,0,size-1),size) and len(set(value)) == len(value)


def block(value, size):
    return (isinstance(value, dict) and set(value) == {'bt','fp','lp','ls'}
            and integer(value['bt'],1,2) and integer(value['ls'],0,2)
            and integer(value['fp'],0,size-1) and integer(value['lp'],value['fp'],size-1))


def banquet_blocks(value, columns):
    """韩宫御宴新增组合格须对应本次补入的同列编号，不能用变化后的 eb 覆盖原值。"""
    if value is None:
        return True
    if not value or not indexed(value, lambda b: block(b,30),30):
        return False
    occupied = set()
    for key,b in value.items():
        first,last = b['fp'],b['lp']
        col = first//5
        cells = set(range(first,last+1))
        if (not 1 <= col <= 4 or last//5 != col or not 2 <= len(cells) <= 4
                or int(key) not in (columns[col] or []) or occupied & cells):
            return False
        occupied.update(cells)
    return True


def banquet_result(value, si):
    """变框表沿用上一步编号，补位表使用重排后的编号。按位置和框类型唯一配对。"""
    if not isinstance(value, dict) or value.get("esteb") is None:
        return cascade_result(value, 30, "banquet_result")
    old, changes = value["esteb"], value.get("esst")
    frames, board, sync = si.get("ebb"), si.get("orl"), si.get("csr")
    if (not old or not indexed(old, lambda b: block(b, 30), 30)
            or not isinstance(changes, dict) or not isinstance(frames, dict)
            or not isinstance(board, list) or len(board) != 30
            or not isinstance(sync, list) or not sync):
        return False
    current = {}
    for key, frame in old.items():
        change = changes.get(key)
        first, last = frame["fp"], frame["lp"]
        matches = [n for n, item in frames.items() if item == frame]
        if (not isinstance(change, dict) or first//5 not in sync[1:]
                or len(matches) != 1 or matches[0] in current):
            return False
        symbol = change.get("ns")
        if (not integer(symbol, 0, 12) or symbol == 1
                or (frame["bt"], frame["ls"]) != ((2, 1) if symbol == 0 else (1, 1))
                or any(type(s) is not int or s != symbol for s in board[first:last+1])):
            return False
        current[matches[0]] = frame
    # 只在结构检查时换算编号，原字段原样保留供跨步核对。
    return cascade_result(dict(value, esteb=current), 30, "banquet_result")


def cascade_result(value, size, spec):
    if value is None:
        return True
    required = {
        'apollo_result': {'bweb','espt','esst','neb','nes','rns'},
        'oriental_result': {'bweb','espt','esst','neb','nes','rns','trns'},
        'qilin_result': {'bweb','espt','esst','rc','rns'},
        'crypto_result': {'bweb','espt','esst','rc','rns','ansb','csw','rnebk'},
        'banquet_result': {'bweb','espt','esst','esteb','isr','rc','rnebk','rns','trns'},
        'spirit_result': {'espt','neb','nes','rns'},
    }[spec]
    if not isinstance(value,dict) or set(value) != required:
        return False
    def replacement(v):
        return (isinstance(v,dict) and set(v)=={'ns','os'} and integer(v['ns'],0,12)
                and (integer(v['os'],0,12) or spec=='crypto_result' and type(v['os']) is int and v['os']==99))
    def movement(v):
        return (isinstance(v,dict) and set(v)=={'op','np'} and positions(v['np'],size)
                and (positions(v['op'],size) or spec=='crypto_result' and v['op'] is None))
    for field,check in [('esst',replacement),('espt',movement),('bweb',lambda b:block(b,size)),
                        ('neb',lambda b:block(b,size)),('nes',lambda cells:positions(cells,size))]:
        if field in value and value[field] is not None and not indexed(value[field],check,size+1):
            return False
    if 'rc' in value and not integer(value['rc'],1,size):
        return False
    def symbol(v):
        if spec=='oriental_result':
            return (isinstance(v,dict) and set(v)=={'bt','ls','si','sl'} and type(v['bt']) is int
                    and v['bt'] in (-1,1,2) and integer(v['ls'],1,2) and integer(v['si'],0,12)
                    and integer(v['sl'],1,3))
        if spec=='crypto_result':
            return isinstance(v,list) and 1<=len(v)<=2 and all(integer(n,0,size-1) for n in v)
        return integer(v,0,12)
    if not vector(value['rns'], lambda col:vector(col,symbol,size//6), 6, exact=True):
        return False
    if spec=='oriental_result':
        return vector(value['trns'],symbol,4)
    if spec=='banquet_result':
        return (size==30 and type(value['isr']) is bool and vector(value['trns'],symbol,4)
                and vector(value['rnebk'],lambda col:col is None or positions(col,size),6,exact=True)
                and banquet_blocks(value['esteb'],value['rnebk']))
    if spec=='crypto_result':
        return ((value['ansb'] is None or positions(value['ansb'],size))
                and vector(value['csw'],lambda n:integer(n,0,1),6,exact=True)
                and (value['rnebk'] is None or vector(value['rnebk'],
                     lambda col:col is None or positions(col,size),6,exact=True)))
    return True


def validate(spec, value, size):
    if spec.endswith('_result'):
        return cascade_result(value,size,spec)
    if value is None:
        return spec != 'bonus_wild'
    if spec == 'bonus_wild':
        return (isinstance(value,dict) and set(value)=={'bwsk','bwsp','m'}
                and (integer(value['m'],1,12) or integer(value['m'],15,15))
                and (value['bwsp'] is None or positions(value['bwsp'],size))
                and (value['bwsk'] is None or vector(value['bwsk'],lambda n:integer(n,1,10),3,exact=True)))
    if spec == 'block_map':
        return indexed(value,lambda b:block(b,size),size+1)
    if spec == 'cells_by_block':
        return indexed(value,lambda v:positions(v,size),size+1)
    if spec == 'grocery_columns':
        return indexed(value,lambda v:vector(v,lambda n:integer(n,1,90),6),6)
    if spec == 'grocery_marks':
        return indexed(value,lambda v:integer(v,2,50),size)
    if spec == 'qilin_marks':
        return indexed(value,lambda n:integer(n,0,1),size)
    raise ValueError('未注册的掉落结构')
