"""只解析已由同款原件核实的 PG JSON 扩展。这里不提供计奖或补造缺失字段。"""
import math


# 同款 v2 原包中核实的盘面长度、字段类型和值。未知形态继续进入待适配。
V2_FIELDS = {
    'alibabas-cave-of-fortune': (15, {'cactw':'zero_amount','bsc':(0,),'icct':'false','rsa':(0,),
                                       'clac':'reel_counter','cl':range(6),'csc':range(3)}),
    'egypts-book-of-mystery': (30, {'mcs':(-1,0,4,5,6,10,11,12,13),'mcsp':'reel_cell_groups','mtrlcsp':'top_positions'}),
    'galaxy-miner': (9, {'ri':'reel_miner_board','cc':range(6),'ccp':'reel_miner_cells'}),
    'hood-vs-wolf': (15, {'bf':'reel_hood_balance','sf':'reel_hood_feature'}),
    'symbols-of-egypt': (9, {'brl':'reel_egypt_board','obrl':'reel_egypt_board',
                              'hbp':'reel_egypt_positions','hbpb':'reel_egypt_positions'}),
    'circus-delight': (15, {'lwm':'reel_circus_lines', 'fs':'circus_free'}),
    'leprechaun-riches': (36, {'fs':'leprechaun_free'}),
    'phoenix-rises': (15, {'fs':'phoenix_free'}),
    'jewels-of-prosperity': (24, {'fs':'jewels_free'}),
    'santas-gift-rush': (15, {'isa':'flag','srl':'reel_gifts','cpf':'reel_gift_award','hsf':'reel_gift_feature'}),
    'emperors-favour': (15, {'sr':'reel_emperor_cells','bns':'reel_emperor_bonus'}),
    'dragon-legend': (15, {'wdi':'reel_dragons','fs':'reel_dragon_free'}),
    'skylight-wonders': (25, {'wfp':'positions','cp':'reel_sky_prize'}),
    'jack-the-giant-hunter': (40, {'iwwm':'flag','rsct':(0,),'fp':'reel_forest','iim':'reel_true','fsct':(0,),
                                   'crh':'reel_four_rows','prh':'reel_previous_rows','mnoef':'reel_forest_counts'}),
    'secrets-of-cleopatra': ((12,16,20,24,28,32,36), {'ifsg':'cleopatra_trigger','acw':'amount','twwm':'amount',
                                 'swm':'cleopatra_wins','wwp':'positions','ix':'flag','rs':'cleopatra_column','fs':'cleopatra_free'}),
    'bali-vacation': ((12,16,20), {'acw':'zero_amount','ix':'flag','fbst':(0,),'fa':'flag','rs':'reel_bali'}),
    'jack-frosts-winter': ((12,16,20), {'agmfb':(0,),'acw':'amount','wwp':'positions','symc':'reel_symbol_counts','ix':'flag','rs':'reel_frost'}),
    'journey-to-the-wealth': (15, {'cfp':'positions', 'cfs':'wealth_symbol'}),
    'dragon-hatch': (25, {'cb':(0,), 'cbc':(0,)}),
    'ninja-vs-samurai': (15, {'evt':'ninja_event', 'evts':'ninja_queue', 'nevts':'ninja_extra',
                              'nm':(0,2,3,5), 'smri':'reel_positions'}),
    'candy-burst': (36, {'cp':'candy_clusters','pwp':'candy_marks','pft':'candy_prize','cls':'candy_columns'}),
    'guardians-of-ice--fire': (18, {'stwm':'amount', 'slwm':'amount', 'slw':'amount', 'snw':'reel_symbol_counts'}),
    'thai-river-wonders': (30, {'wbwp':'positions'}),
    'treasures-of-aztec': (30, {'ngml':'aztec_multiplier','ptbrp':'positions'}),
    'win-win-won': (3, {'bn':(1,), 'frl':'win_full_board', 'ist':'false', 'wc':(0,),
                         'irs':'false', 'itw':'false', 'rc':(0,)}),
    'gem-saviour-sword': (5, {'frl':'sword_full_board'}),
    'tree-of-fortune': (15, {'pha':'tree_columns', 'ha':'tree_columns'}),
    'legend-of-hou-yi': (15, {'shd':'arrow_marks', 'pow':'positions'}),
    'queen-of-bounty': (20, {}),
    'galactic-gems': (25, {'blk':'gem_blocks','bns':'reel_gem_bonus','snw':'reel_symbol_counts'}),
    'spirited-wonders': (28, {'spc': (0,1,2), 'msp': 'spirit_cells'}),
    'butterfly-blossom': (20, {'gmi': (0,), 'saw': 'zero_amount', 'tlw': 'zero_amount'}),
    'bakery-bonanza': (30, {'lgm': (0,)}),
    'win-win-fish-prawn-crab': (28, {'btw': 'amount'}),
    'garuda-gems': (24, {'fm': (1,), 'wcc': (0,), 'nwcc': (0,1,2,3), 'fnm': (1,3), 'atw': 'zero_amount'}),
    'majestic-treasures': (25, {'ogs': 'positions', 'gs': 'positions', 'rc': 'false', 'ogml': (1,)}),
    'legend-of-perseus': (30, {'esm': 'reel_map', 'esmb': 'reel_map'}),
    'diner-delights': (36, {'nmk': 'positions', 'sm': 'position_map', 'afw': 'zero_amount', 'tm': (0,1)}),
    'battleground-royale': (19, {'smc': (-1,2,3,4,6), 'smcp': 'positions'}),
    'mask-carnival': (20, {'osp': 'positions', 'cfwp':'positions', 'rs': 'mask_result', 'fs':'mask_free'}),
    'dreams-of-macau': (30, {'pr': 'positions', 'wbwp': 'positions', 'tpr': 'top_positions', 'fs': 'macau_free'}),
    'heist-stakes': (19, {'iwf': 'flag', 'osc': (0,1,2,3), 'fs': 'multiplier_free'}),
    'mr-hallow-win': (20, {'bns': 'halloween_bonus'}),
    'wild-fireworks': (20, {'fs': 'wild_fireworks_free'}),
    'hawaiian-tiki': (24, {'gmi': (0,), 'gmib': (0,), 'ewp': 'two_groups', 'ewpb': 'two_groups',
                           'ewl': 'group_lengths', 'oew': 'group_origins'}),
    'emoji-riches': (36, {'acw': 'amount', 'fs': 'multiplier_free', 'rs': 'emoji_result'}),
    'supermarket-spree': (36, {'nmk':'positions', 'sm':'grocery_marks', 'bsm':'grocery_marks',
                                'afw':'amount', 'tm':range(51), 'cls':'grocery_columns'}),
    'the-queens-banquet': (30, {'csr':'top_reels','esbor':'cells_by_block','ebbor':'block_map','pr':'positions','rs':'banquet_result'}),
    'rise-of-apollo': (36, {'fmbwf':'bonus_wild','wbwp':'positions','rs':'apollo_result'}),
    'oriental-prosperity': (30, {'ntsp':'top_positions','tsp':'top_positions','utsp':'top_positions',
                                 'lgm':(0,1,2,4,6,8,10,12,14),'csc':range(8),'usp':'positions',
                                 'wbwp':'positions','rs':'oriental_result'}),
    'crypto-gold': (36, {'mm':(0,1),'mnm':(0,1),'wbwp':'positions','pr':'positions','ebbf':'block_map',
                        'rs':'crypto_result','fs':'crypto_free'}),
    'ways-of-the-qilin': (36, {'rs':'qilin_result','ssi':'qilin_scatter_marks','fs':'qilin_free'}),
    'rave-party-fever': (49, {'fft':'rave_flag','pft':'three_zeroes','ft':'three_zeroes','fp':'three_positions',
                              'ngm':(1,), 'iff':'false', 'cft':(0,)}),
    'mystical-spirits': (30, {'em':'spirit_multipliers','emb':'prior_spirit_multipliers',
                              'eo':'spirit_offsets','eob':'prior_spirit_offsets','rs':'spirit_result'}),
    'cruise-royale': (24, {'actw':'amount', 'otrl':'cruise_top','twpl':'top_positions','owsp':'positions',
                          'wcp':'cruise_marks','trns':'cruise_new_symbols'}),
    'super-golf-drive': (36, {'bmtw':'amount', 'ms':(-1,0,8,11)}),
    'forge-of-wealth': (30, {'atw':'amount', 'ima':'flag'}),
    'wild-heist-cashout': (15, {'rsmw':'flag','trtw':'amount','trtwbm':'amount','rtwbm':'amount',
                                'trswp':(*range(15),99),'ptrswp':(*range(15),99),
                                'otrl':'heist_board','fswp':'heist_pair','trsnww':'heist_counts','trlw':'heist_wins',
                                'trptbr':'positions','trwp':'heist_hits','trwpl':'positions'}),
    'gladiators-glory': (19, {'actw':'amount','cwsp':'gladiator_positions','fs':'gladiator_free'}),
    'shark-bounty': (30, {'imff':'flag','icp':'flag','ctbb':'amount','pfmf':'reel_shark_marks','fmf':'reel_shark_marks','nfmf':'reel_shark_marks'}),
    'medusa-2-the-quest-of-perseus': (15, {'ssc':range(4),'ms':range(13),'msb':range(13),
                                          'ft':'medusa_feature','sr':'medusa_reels','bns':'medusa_bonus','fs':'medusa_free'}),
    'mafia-mayhem': (22, {'cc':'flag', 'gswp':'positions'}),
    'safari-wilds': (32, {'ogm':(1,)}),
    'lucky-clover-riches': (30, {'inwsf':'flag','ptu':'positions','ifa':'flag'}),
    # 本版同一母局实录连续七步。只扩展观察到的整数取值，不据此推定计奖或上限。
    # 丧尸危机原窗 1840 的同一连消中，右侧标记依次为 0、1、2。
    'zombie-outbreak': (22, {'lml':(0,1,2),'rml':(0,1,2),'wc':(0,),'cc':(0,1,2,3,4,5,6)}),
    'tsar-treasures': (18, {'tsp':'positions'}),
    'chocolate-deluxe': (36, {'actw':'zero_amount'}),
    'gemstones-gold': (30, {'cgm':(0,1),'mf':'gem_reels','ir':'flag'}),
    'geishas-revenge': (29, {'cgm':(0,1,6),'ir':'flag'}),
    'mystic-potion': (36, {'cgm':(0,1),'gmb':(0,1),'bsm':'potion_sizes','bsp':'potion_blocks'}),
    'museum-wonders': (26, {'twbasw':'zero_amount','stbb':'amount','rs':'museum_result'}),
    'yakuza-honor': (25, {'gmbc':'honor_columns','pgmbc':'honor_columns'}),
    'rio-fantasia': (9, {'fst':'flag','igm':'false','ifs':'false'}),
    'mr-treasures-fortune': (12, {'izt':'flag','ifs':'false'}),
    'graffiti-rush': (16, {'iesf':'false'}),
    'incan-wonders': (9, {'ism':'false','rcl':(-1,1),'ibs':'false','isf':'false'}),
    'fortune-snake': (12, {'irfs':'false','itff':'false','rcs':(0,),'itr':'false','ifsw':'flag'}),
    'grimms-bounty-hansel--gretel': (15, {'ib':'false','lswc':(0,2),'hswc':(0,3),'fsg':(0,1),
        'pibs':'false','phswc':(0,),'plswc':(0,),'asc':(0,1,2),'ibs':'false','pfsg':(0,)}),
    'diner-frenzy-spins': (35, {'nsrh':(4,),'hss':(0,),'lss':(0,),'stkc':(0,),'crh':(4,),'irs':'false'}),
    'pharaoh-royals': (9, {'nrl':(-1,),'inrl':'false','fnrl':(-1,0,1,2),'nd':(-1,0,1),
        'iasw':'false','smp':(-1,0,2),'ifw':'false'}),
    # 原窗 1813 第 393、402 行分别为标记 8、3，实际倍率为 2、30。只保留已见标记，倍率另读 gm。
    'doomsday-rampage': (15, {'gmi':(0,1,2,3,4,5,6,7,8),'grs':'five_flags','iwa':'three_flags','ist':'flag',
        'irs':'false','itw':'false','rc':(0,)}),
    'knockout-riches': (18, {'skcb':'knockout_marks','skc':'knockout_marks','fw':'zero_amount','pnow':(0,1),'ifp':'false'}),
    'reel-love': (15, {'wa':'amount','gm':'love_multipliers','lwbm':'love_line_amounts','fs':'love_free'}),
    'dead-mans-riches': (15, {'ifss':'false','ir':'flag','wdm':'single_marks','wlm':'empty_map','fbt':'ship_feature_bet'}),
    'oishi-delights': (40, {'mib':(-1,0,1,2),'bp':'symbol_groups','bpf':'symbol_groups'}),
    'kraken-gold-rush': (30, {'cpc':(0,),'ir':'false','bp':'symbol_groups','bpf':'symbol_groups','mas':'false','ppc':(0,)}),
    'majestic-empire': (30, {'tteb':'top_groups'}),
}


def _v2_value(spec, value, size):
    if isinstance(spec, (tuple,range)):
        return type(value) is int and value in spec
    if spec == 'zero_amount':
        return _number(value) and value == 0
    if spec == 'false':
        return value is False
    if spec == 'flag':
        return type(value) is bool
    if spec == 'amount':
        return _number(value) and value >= 0
    if spec in ('five_flags','three_flags'):
        if value is None and spec=='three_flags':
            return True
        return isinstance(value,list) and len(value)==(5 if spec=='five_flags' else 3) and all(type(n) is bool for n in value)
    if spec.startswith('reel_') and spec not in ('reel_positions','reel_map'):
        from pg_reel_fields import valid_field
        return valid_field(spec,value,size)
    if spec in ('tree_columns', 'win_full_board', 'sword_full_board', 'cruise_new_symbols'):
        if value is None:
            return spec in ('cruise_new_symbols','tree_columns')
        length, limit = {'tree_columns': (5,4), 'win_full_board': (9,7),
                         'sword_full_board': (15,17), 'cruise_new_symbols': (3,13)}[spec]
        return isinstance(value,list) and len(value)==length and all(type(n) is int and 0<=n<=limit for n in value)
    if spec == 'knockout_marks':
        return isinstance(value,list) and value in ([-1,-1,-1],[0,-1,-1]) and all(type(n) is int for n in value)
    if spec == 'museum_result':
        if value is None:
            return True
        if not isinstance(value,dict) or set(value)!={'espt','esst','nebk','rns'}:
            return False
        columns=value['rns']
        return (value['espt']=={} and value['esst']=={} and _positions(value['nebk'],5)
                and isinstance(columns,list) and len(columns)==5 and all(
                    isinstance(col,list) and len(col)<=6 and all(type(n) is int and 0<=n<=13 for n in col)
                    for col in columns))
    if spec == 'wealth_symbol':
        return value is None or (type(value) is int and value in (2,5))
    if spec == 'reel_positions':
        return value is None or _positions(value,5)
    if spec == 'cruise_marks':
        return value is None or (isinstance(value,list) and len(value)<=size and all(
            isinstance(mark,dict) and set(mark)=={'item1','item2','item3'} and
            type(mark['item1']) is int and mark['item1'] in (1,2) and
            type(mark['item2']) is int and 0<=mark['item2']<size and mark['item3'] is True for mark in value))
    if spec == 'love_line_amounts':
        return value is None or (isinstance(value,dict) and set(value)<={str(i) for i in range(1,21)}
                                 and all(_number(n) and n>=0 for n in value.values()))
    if spec == 'arrow_marks':
        return value is None or (isinstance(value,dict) and set(value)<={str(i) for i in range(size)}
                                 and all(type(v) is bool for v in value.values()))
    if spec == 'gem_blocks':
        return value is None or (isinstance(value,dict) and set(value)=={'bp','bpb','up'} and
                                 _positions(value['bp'],size) and _positions(value['bpb'],size) and (value['up'] is None or
                                 _positions(value['up'],size) and set(value['up'])==set(value['bpb'])-set(value['bp'])))
    if spec == 'three_unset':
        return value == [-1,-1,-1] and all(type(n) is int for n in value)
    if spec == 'love_multipliers':
        return value is None or isinstance(value,list) and len(value)==3 and all(
            isinstance(item,dict) and set(item)=={'gs','isw','m'} and type(item['isw']) is bool and
            type(item['gs']) is int and item['gs']==index and type(item['m']) is int and item['m']==1
            for index,item in enumerate(value,2))
    if spec=='single_marks':
        return value is None or isinstance(value,dict) and set(value)<={str(i) for i in range(size)} and all(type(n) is int and n==1 for n in value.values())
    if spec=='ship_feature_bet':
        return value is None or (_number(value) and value in (100,120))
    if spec in ('symbol_groups','top_groups'):
        limit=5 if spec=='top_groups' else size
        return value is None or (isinstance(value,dict) and set(value)<={str(i) for i in range(size)} and
            all(_positions(group,limit) and len(group)>=2 for group in value.values()) and
            len({n for group in value.values() for n in group})==sum(map(len,value.values())))
    if spec in ('cruise_top','heist_board','three_zeroes'):
        length=4 if spec=='cruise_top' else 15 if spec=='heist_board' else 3
        allowed=(0,) if spec=='three_zeroes' else range(14)
        return isinstance(value,list) and len(value)==length and all(type(n) is int and n in allowed for n in value)
    if spec=='rave_flag':
        return isinstance(value,dict) and set(value)=={'65'} and type(value['65']) is int and value['65']==0
    if spec=='mask_free':
        if value is None:
            return True
        if not isinstance(value,dict) or set(value)!={'aw','cmbv','lwa','nosa','pmbv','s','ts','twbm'}:
            return False
        return (all(_number(value[k]) and value[k]==0 for k in ('cmbv','lwa','pmbv','twbm'))
                and _number(value['aw']) and value['aw']>=0
                and type(value['ts']) is int and value['ts'] in (10,11,12)
                and type(value['s']) is int and 0<=value['s']<=value['ts']
                and type(value['nosa']) is int and value['nosa'] in (0,1))
    if spec in ('heist_counts','heist_wins','heist_hits'):
        return value is None or (isinstance(value,dict) and bool(value) and set(value)<={'7','8'} and
                                 all((_positions(n,size) if spec=='heist_hits' else
                                      type(n) is int and n==1 if spec=='heist_counts' else _number(n) and n>=0)
                                     for n in value.values()))
    if spec == 'gem_reels':
        observed = {'l': (-1,0,1,2,3), 't': (-1,0,1,2), 'v': (0,2,3,5,8,10,15,20,30,40,50,70,200)}
        return (isinstance(value,dict) and set(value)==set(observed) and all(
            isinstance(col,dict) and set(col)==set(map(str,range(6))) and
            all(type(n) is int and n in observed[key] for n in col.values()) for key,col in value.items()))
    if spec == 'potion_blocks':
        return isinstance(value,list) and len(value)<=size and all(_positions(a,size) for a in value)
    if spec in ('potion_sizes','honor_columns'):
        length,allowed=(6,(2,3,5,10,15,20,35,50)) if spec=='potion_sizes' else (5,(0,5,10))
        return isinstance(value,list) and len(value)==length and all(type(n) is int and n in allowed for n in value)
    if spec=='empty_map':
        return value is None or (isinstance(value,dict) and not value)
    if spec=='heist_pair':
        return value is None or (isinstance(value,list) and len(value)==2 and all(type(n) is int and 0<=n<15 for n in value))
    if spec in ('three_positions','medusa_reels'):
        if value is None:
            return spec!='three_positions'
        return (_positions(value,5 if spec=='medusa_reels' else size) and
                len(value) in {'three_positions':(3,), 'medusa_reels':(1,2,3)}[spec])
    if spec in ('spirit_multipliers','prior_spirit_multipliers','spirit_offsets','prior_spirit_offsets'):
        if value is None:
            return spec.startswith('prior_')
        allowed=(1,) if spec.endswith('multipliers') else (0,3,4)
        return isinstance(value,dict) and set(value)=={'2','3','4'} and all(type(n) is int and n in allowed for n in value.values())
    if spec.startswith('medusa_'):
        return _medusa_field(spec,value)
    if spec in ('positions', 'top_positions'):
        return value is None or _positions(value, 4 if spec == 'top_positions' else size)
    if spec == 'top_reels':
        return value is None or (_positions(value,5) and len(value) in (2,3) and 0 not in value)
    if spec == 'mask_result':
        return isinstance(value, dict) and set(value) == {'sc'} and type(value['sc']) is int and value['sc'] in range(7)
    if spec in ('group_origins', 'group_lengths', 'two_groups'):
        if not isinstance(value, list) or len(value) != 2:
            return False
        if spec == 'two_groups':
            return all(seq is None or (isinstance(seq, list) and len(seq) in (1,5) and _positions(seq,size)) for seq in value)
        allowed = range(size) if spec == 'group_origins' else (0,1,5)
        return all(type(n) is int and n in allowed for n in value)
    if spec in ('multiplier_free', 'macau_free', 'halloween_bonus','crypto_free','qilin_free','wild_fireworks_free'):
        if value is None:
            return True
        counts, amounts = {
            'multiplier_free': (('as','s','ts','gml'), ('aw',)),
            'macau_free': (('s','ts','m','nm','nosa'), ('aw','lwa')),
            'halloween_bonus': (('s','ts'), ('aw','lwa','cmbv','pmbv','twbm')),
            'crypto_free': (('as','s','ts','m','nm'), ('aw','lwa')),
            'qilin_free': (('as','s','ts','m','nm','mi'), ('aw','lwa')),
            'wild_fireworks_free': (('s','ts'), ('aw',)),
        }[spec]
        optional = {'wm'} if spec == 'halloween_bonus' else set()
        if spec == 'wild_fireworks_free':
            if not isinstance(value,dict) or 'swp' not in value or (
                    value['swp'] is not None and not _positions(value['swp'],size)):
                return False
            # 火树赢花的免费局可只返回累计奖额 aw。带 lwa 的旧回包仍须核验其金额。
            if 'lwa' in value:
                amounts += ('lwa',)
            optional = {'swp'}
        if spec == 'macau_free' and isinstance(value, dict) and 'cmbv' in value:
            # 同款免费局还有成对携带这两个零金额的回包。
            if not all(_number(value.get(k)) and value[k] == 0 for k in ('cmbv', 'pmbv')):
                return False
            amounts += ('cmbv', 'pmbv')
        if not isinstance(value,dict) or set(value) - optional != set(counts + amounts):
            return False
        if not all(type(value[k]) is int and value[k] >= 0 for k in counts) or value['s'] > value['ts']:
            return False
        if not all(_number(value[k]) and value[k] >= 0 for k in amounts):
            return False
        return 'wm' not in value or (isinstance(value['wm'], dict) and
                all(k in {str(i) for i in range(size)} and type(v) is int and 0 <= v < size for k,v in value['wm'].items()))
    if spec == 'emoji_result':
        if value is None:
            return True
        if not isinstance(value, dict) or set(value) != {'rns','ssp','swp','wcp'}:
            return False
        columns = value['rns']
        return (isinstance(columns, dict) and set(columns) <= {str(i) for i in range(6)}
                and all(isinstance(seq, list) and len(seq)==6 and all(type(n) is int and -1<=n<=9 for n in seq)
                        for seq in columns.values())
                and _positions(value['ssp'],size) and _positions(value['swp'],size)
                and isinstance(value['wcp'],list) and all(_positions(group,size) for group in value['wcp']))
    if spec == 'position_map' and value is None:
        return True
    if spec not in ('position_map','reel_map'):
        from pg_cascade_fields import validate
        return validate(spec,value,size)
    keys, values = ((range(size), (2,3,4,5)) if spec == 'position_map'
                    else (range(1,6), (3,4,5,7,8,10)))
    return (isinstance(value, dict) and set(value) <= {str(i) for i in keys}
            and all(type(n) is int and n in values for n in value.values()))


def _number(value):
    return type(value) in (int, float) and -1e12 <= value <= 1e12 and math.isfinite(value)


def _medusa_field(spec, value):
    if value is None:
        return True
    if not isinstance(value,dict):
        return False
    if spec=='medusa_feature':
        return (set(value)=={'ma','ssc'} and type(value['ma']) is int and value['ma'] in (0,1,3,4,5,6,7,11)
                and type(value['ssc']) is int and -1<=value['ssc']<=2)
    if spec=='medusa_bonus':
        return (set(value)=={'ca','s','sl','ssc','wa'} and value['s']==[99,99,99] and value['sl']==99
                and all(type(i) is int for i in [*value['s'],value['sl']]) and all(value[k] is None for k in ('ca','wa','ssc')))
    if spec!='medusa_free' or set(value)!=set('as aw awp hp hpb hr ihp s ts vhp'.split()):
        return False
    return (value['as'] is None and value['awp'] is None and type(value['ts']) is int and value['ts']==10
            and type(value['s']) is int and 0<=value['s']<=value['ts']
            and all(_number(value[k]) and value[k]>=0 for k in ('hp','hpb','ihp','vhp','aw'))
            and value['hp']<=value['hpb']<=value['ihp'] and isinstance(value['hr'],list) and len(value['hr'])==3
            and all(r is None or (isinstance(r,list) and len(r)==4 and all(type(n) is int and 0<=n<=8 for n in r)) for r in value['hr']))


def _positions(value, size):
    return (isinstance(value, list) and len(value) <= size
            and all(type(p) is int and 0 <= p < size for p in value) and len(set(value)) == len(value))


def _opera_free(value, si):
    if value is None:
        return True
    counters = ('rwsc', 'npsc', 'm', 'as', 's', 'ts')
    positions = {'osp': 30, 'sp': 30, 'otsp': 4, 'tsp': 4}
    if not isinstance(value, dict) or set(value) != set(counters) | set(positions) | {'aw', 'twbm', 'sfr'}:
        return False
    if len(si['rl']) != 30 or not isinstance(si.get('torl'), list) or len(si['torl']) != 4:
        return False
    return (all(type(value[k]) is int and value[k] >= 0 for k in counters)
            and all(_number(value[k]) and value[k] >= 0 for k in ('aw', 'twbm'))
            and all(value[k] is None or _positions(value[k], size) for k, size in positions.items())
            and isinstance(value['sfr'],list)
            and all(type(flag) is int and flag in (4,6) for flag in value['sfr']))


def _mermaid_free(value, si):
    if value is None:
        return True
    if not isinstance(value,dict) or set(value) != set('cmbv as s pmbv aw lwa twbm swlbfs rlbfs ts'.split()):
        return False
    if len(si['rl']) != 15 or not all(type(value[k]) is int and value[k]>=0 for k in ('as','s','ts')):
        return False
    if not all(_number(value[k]) and value[k]>=0 for k in ('cmbv','pmbv','aw','lwa','twbm')):
        return False
    marks,board=value['swlbfs'],value['rlbfs']
    if marks is None or board is None:
        return marks is None and board is None
    return (isinstance(board,list) and len(board)==15 and all(type(n) is int and 0<=n<=11 for n in board)
            and isinstance(marks,dict) and bool(marks) and all(
                k in ('1','3','4') and isinstance(m,dict) and set(m)=={'ls','p'}
                and type(m['p']) is int and 0<=m['p']<15 and type(m['ls']) is int and m['ls'] in (-1,1)
                for k,m in marks.items()))


def _diao_bonus(result, si):
    opening = si['st'] == 1
    stage = si['nst'] if opening else si['st']
    character, fields = {41: ('dz', {'wm','wp'}), 42: ('dc', {'or','wp'}),
                         43: ('lb', {'or','lbp','lbp2'})}[stage]
    if (len(si['rl']) != 15 or not isinstance(result, dict) or set(result) != {'bt','cf','ir'}
            or type(result['bt']) is not int or result['bt'] != stage - 40 or result['ir'] is not opening):
        return False
    config = result['cf']
    if not isinstance(config, dict) or set(config) != {'dz','dc','lb'} or any(
            v is not None for k,v in config.items() if k != character):
        return False
    active = config[character]
    if not isinstance(active, dict) or set(active) != fields:
        return False
    if opening:
        return all(v is None for v in active.values())
    if stage == 41:
        return type(active['wm']) is int and active['wm'] == 4 and bool(active['wp']) and _positions(active['wp'], 15)
    board = active['or']
    if not isinstance(board,list) or len(board) != 15 or any(type(s) is not int or not 0 <= s <= 10 for s in board):
        return False
    return all(v is None or _positions(v, 5 if stage == 42 else 15) for k,v in active.items() if k != 'or')


def _gem_object(key, obj, size):
    # 原回包中英雄、旅程、地图、怪物和遗迹分别有各自的字段和类型。
    shapes = {
        'hr': ('bd mhp hp hpc', 'atk al', '', ''),
        'sp': ('c stg', 'cstg', '', ''),
        'mk': ('act kt', '', 'kc ks', ''),
        'm': ('mc mtgt rnd pz mct', 'if', '', 'mhp mt md hp hpc mdr'),
        'rlc': ('rt tca c rnd tc', 'if', '', ''),
        'ss': ('st act', '', '', ''),
    }
    nums, flags, cells, arrays = (v.split() for v in shapes[key])
    expected = set(nums + flags + cells + arrays)
    if key == 'rlc':
        expected.add('wa')
    if key == 'ss':
        expected.add('es')
    if not isinstance(obj, dict) or set(obj) != expected:
        return False
    if not all(_number(obj[n]) for n in nums) or not all(type(obj[n]) is bool for n in flags):
        return False
    if not all(obj[n] is None or _positions(obj[n], size) for n in cells):
        return False
    if key == 'm':
        if type(obj['mc']) is not int or not 1 <= obj['mc'] <= size:
            return False
        return all(isinstance(obj[n], list) and len(obj[n]) == obj['mc'] and all(map(_number, obj[n])) for n in arrays)
    if key == 'ss' and obj['es'] is not None:
        es = obj['es']
        return (isinstance(es, dict) and set(es) == {'pos', 'sym'}
                and _positions([es['pos']], size) and type(es['sym']) is int)
    return key != 'rlc' or obj['wa'] is None or _number(obj['wa'])


def _buffalo_field(key, value, size):
    def integer(n, low, high):
        return type(n) is int and low <= n <= high

    def symbols(seq, lengths):
        return isinstance(seq, list) and len(seq) in lengths and all(integer(n, 0, 12) for n in seq)

    def mapping(obj, indices, check):
        return (isinstance(obj, dict) and bool(obj) and set(obj) <= {str(i) for i in indices}
                and all(check(item) for item in obj.values()))

    if size not in (12, 16, 20, 24, 28):
        return False
    if key == 'acw':
        return _number(value) and value >= 0
    if key == 'ix':
        return type(value) is bool
    if key == 's':
        return integer(value, 0, 12)
    if value is None:
        return True
    if key in ('bsc', 'bwsc'):
        return mapping(value, range(1, 5), lambda n: integer(n, 3, 8))
    if key == 'scs':
        return mapping(value, range(3, 13), lambda n: integer(n, 3, 17))
    if key == 'lrs':
        return mapping(value, range(4), lambda seq: symbols(seq, range(5, 9)))
    if key == 'fs':
        return (isinstance(value, dict) and set(value) == {'as','aw','rc','s','ts'}
                and all(type(value[k]) is int and value[k] >= 0 for k in ('as','rc','s','ts'))
                and value['s'] <= value['ts'] and _number(value['aw']) and value['aw'] >= 0)
    required = {'ecrl','oecrl','sr'}
    optional = {'pr','ewp','ebwp','ebwsc','nes'}
    if not isinstance(value, dict) or not required <= set(value) <= required | optional:
        return False
    if not (symbols(value['ecrl'], (4,)) and symbols(value['oecrl'], (4,)) and integer(value['sr'], 3, 12)):
        return False
    for name in ('ewp','ebwp','nes'):
        indices = range(3, 13) if name == 'ewp' else range(1, 5)
        if name in value and not mapping(value[name], indices, lambda seq: bool(seq) and _positions(seq, size)):
            return False
    return (('pr' not in value or _positions(value['pr'], size))
            and ('ebwsc' not in value or mapping(value['ebwsc'], range(1, 5), lambda n: integer(n, 3, 8))))


def _mask_ways(ways, positions):
    # 本款 5 列 4 行，每个中奖符号的路数等于各连续中奖列命中格数的乘积。
    if ways is None:
        return not positions
    if not isinstance(ways,dict) or not ways or not isinstance(positions,dict) or set(ways)!=set(positions):
        return False
    for symbol,count in ways.items():
        cells=positions[symbol]
        if symbol not in ("2","3","4","5","6","7","8","9","10") or type(count) is not int or not _positions(cells,20):
            return False
        hits=[sum(cell//4==col for cell in cells) for col in range(5)]
        matched=[n for n in hits if n]
        if len(matched)<3 or hits[:len(matched)]!=matched or count!=math.prod(matched):
            return False
    return True


def _halloween_replacements(value, si):
    if value is None:
        return True
    before, after = si.get('orl'), si['rl']
    if not isinstance(before, list) or len(before) != len(after):
        return False
    if not isinstance(value, dict) or set(value) != {'sr'} or not isinstance(value['sr'], dict):
        return False
    # sr 记录选中的格子，其中可能包含原先已经是目标符号的格子。
    selected = value['sr']
    cells = {str(i): i for i in range(len(after))}
    if (not selected or not selected.keys() <= cells.keys() or
            not all(type(v) is int for v in selected.values()) or len(set(selected.values())) != 1):
        return False
    board = list(before)
    for pos, symbol in selected.items():
        board[cells[pos]] = symbol
    return before != after and board == after


def _clover_positions(key, value, si):
    if key == 'nus':
        if type(value) is not int:
            return False
        if value in (-1, 0):
            return True
        cells, before, after = si.get('ptu'), si.get('orl'), si['rl']
        return (2 <= value <= 11 and _positions(cells, 30) and bool(cells) and
                isinstance(before, list) and len(before) == 30 and
                set(cells) == {i for i, (a, b) in enumerate(zip(before, after)) if a != b} and
                all(type(before[i]) is int and value < before[i] <= 11 and after[i] == value for i in cells))
    if value is None:
        return True
    free = si.get('st') == 22 and isinstance(si.get('fs'), dict)
    if si.get('st') != 4 and not free:
        return False
    if key == 'nwpl':
        wins = si.get('wpl')
        return (_positions(value, 30) and _positions(wins, 30) and set(value) <= set(wins)
                and bool(value) == si.get('inwsf'))
    before, after = si.get('orl'), si['rl']
    if not isinstance(value, dict) or si.get('ifa') is not True or not isinstance(before, list) or len(before) != 30:
        return False
    # 特殊格内的对子表示盘面符号发生的替换。只接受能从前后盘面复核的结果。
    board = list(before)
    positions = {str(i) for i, symbol in enumerate(after) if symbol == 33}
    if free:
        positions.update(('30', '31', '32'))
    if not set(value) <= positions:
        return False
    wins = si.get('wpl')
    if not _positions(wins, 30):
        return False
    for pos in sorted(value, key=int):
        pair = value[pos]
        if (not isinstance(pair, list) or len(pair) != 2
                or not all(type(n) is int and 2 <= n <= 11 for n in pair)
                or pair[1] != pair[0] - 1):
            return False
        for i in wins:
            if board[i] == pair[0]:
                board[i] = pair[1]
    return after == board


def _queen_bonus(key, value, si):
    # 五次档只接纳已见的选择和免费局倍率，未见的倍率继续登记。
    free=si.get('fs')
    if key=='fs':
        if value is None:
            return si.get('st') not in (21,22) and si.get('nst') not in (21,22)
        if not isinstance(value,dict) or set(value)!={'as','s','aw','ft','ts'}:
            return False
        if not all(type(value[k]) is int and value[k]>=0 for k in ('as','s','ft','ts')):
            return False
        if value['ft']==2:
            left=value['s']
            return (value['ts']==5 and value['as']==0 and left<=5 and _number(value['aw']) and value['aw']>=0
                    and ((si.get('st')==3 and si.get('nst')==21 and left==5 and value['aw']==0)
                         or (si.get('st') in (21,22) and left<5 and si.get('nst') in (1,21,22)
                             and (si['nst']==22 or (si['nst']==1)==(left==0)))))
        if not ((value['ft']==1 and value['ts']>=10) or (value['ft']==0 and value['ts']==20 and value['as']==0)) or max(value['s'],value['as'])>value['ts']:
            return False
        return (_number(value['aw']) and value['aw']>=0 and
                (si.get('nst')!=1 or value['s']==0))
    if value is None:
        return free is None
    if not isinstance(value,dict) or set(value)!={'m','sc'} or type(value['sc']) is not int or not 0<=value['sc']<=20:
        return False
    mult=value['m']
    if type(mult) is not int:
        return False
    if free is None:
        return mult in (1,2,3,5)
    if not _queen_bonus('fs',free,si):
        return False
    if free['ft']==2:
        if si['st']!=3:
            return mult in (6,12)
        # 连消后选档仍显示触发盘的三倍。整局检查还须与上一盘逐格匹配。
        board=si.get('rl')
        return mult==1 or (mult==3 and isinstance(board,list) and len(board)==20
                           and value['sc']==board.count(1)==3
                           and si.get('tb')==si.get('tbb')==si.get('tw')==0)
    # 十次档选档回包仍可保留触发盘面的 1 倍。首个免费步骤继续按免费局倍率核验。
    if free['ft']==1 and mult==1:
        return (si.get('st')==3 and si.get('nst')==21 and free['ts']==free['s']==10
                and free['as']==free['aw']==0 and value['sc']==si['rl'].count(1)==3
                and si.get('tb')==si.get('tbb')==si.get('tw')==0)
    return mult in ((1,2,3,5) if free['ft']==0 else (3,6,9,20))


def _outbreak_free(value, si):
    # 校验本版免费局的计数结构。奖级、收集倍率和逐步金额仍需独立复算。
    st,nst=si.get('st'),si.get('nst')
    if value is None:
        return st not in (21,22) and nst not in (21,22)
    if not isinstance(value,dict) or set(value)!={'ssaw','rc','as','s','aw','ts'}:
        return False
    if not all(type(value[k]) is int and 0<=value[k]<=2147483647 for k in ('rc','as','s','ts')):
        return False
    if not all(_number(value[k]) and value[k]>=0 for k in ('ssaw','aw')):
        return False
    total,left=value['ts'],value['s']
    if total<15 or left>total or value['as']>total:
        return False
    if st in (1,4) and nst==21:
        sc=si.get('sc')
        return type(sc) is int and 3<=sc<=22 and left==total==15+2*(sc-3) and value['rc']==value['as']==0
    return st in (21,22) and nst in (21,22,1) and (nst!=1 or left==0)


def _clover_free(value, si):
    if value is None:
        return si.get('st') in (1, 4) and si.get('nst') in (1, 4)
    if (not isinstance(value, dict) or set(value) != {'s', 'ts', 'as', 'aw', 'lwa', 'cmbv', 'pmbv'}
            or any(type(value[k]) is not int for k in ('s', 'ts', 'as'))
            or value['ts'] not in range(15, 16 + 2 * (len(si['rl']) - 3), 2)
            or not 0 <= value['s'] <= value['ts'] or value['as'] != 0
            or not all(_number(value[k]) and value[k] == 0 for k in ('cmbv', 'pmbv', 'lwa'))
            or not _number(value['aw']) or not 0 <= value['aw'] <= si['aw']):
        return False
    state = (si['st'], si['nst'])
    if state in ((1, 21), (4, 21)):
        scatters = si['rl'].count(1)
        return (scatters >= 3 and value['s'] == value['ts'] == 15 + 2 * (scatters - 3)
                and value['aw'] == 0 and (si['tb'] > 0 if state[0] == 1 else si['tb'] == 0))
    if si['tb'] != 0 or value['s'] >= value['ts'] or value['aw'] < si['tw']:
        return False
    if state == (21, 22):
        # 最后一次免费旋转也能留下尚待结算的中奖盘面。
        return si.get('inwsf') is True and bool(si.get('wp'))
    if state in ((21, 1), (22, 1)):
        return value['s'] == 0
    return state in ((21, 21), (22, 21)) and value['s'] > 0


def _fish_free(fs,si):
    """只识别实录的三次奖励结构。tsc 是进入 21 的累计次数，不能拿 ts 当整局次数上限。"""
    if (not isinstance(fs,dict) or set(fs)!={'s','ts','tsc','aw'}
            or any(type(fs[k]) is not int for k in ('ts','tsc','s'))
            or fs['ts']!=3 or not 0<=fs['s']<=3 or fs['tsc']<0
            or not _number(fs['aw']) or fs['aw']<0 or not _number(si.get('tw'))
            or si['tw']<0 or not _number(si.get('aw')) or not si['tw']<=fs['aw']<=si['aw']):
        return False
    if si.get('st')==1:
        return (si.get('nst')==21 and si.get('sc')==3 and si['rl'].count(1)==3
                and _number(si.get('tb')) and si['tb']>0 and si['tb']==si.get('tbb') and si['tw']==si['aw']==0
                and fs['tsc']==0 and fs['s']==3)
    counts=si.get('fstc') or {}
    return (si.get('st') in (21,22) and si.get('tb')==si.get('tbb')==0
            and isinstance(counts,dict) and fs['tsc']>0 and type(counts.get('21')) is int
            and counts['21']==fs['tsc'] and fs['s']>=3-fs['tsc']
            and (not si['tw'] or fs['s']>0)
            and si.get('nst')==(22 if si['tw'] else 21 if fs['s'] else 1))


def _snake_respin(si):
    """原表六种普通符号仅在两侧，中列仅百搭。结束标记按同一步核对，相邻盘与说明页的差异另记。"""
    symbol, flag = si.get("rcs"), si.get("itff")
    board = si["rl"]
    state = (si.get("st"), si.get("nst"))
    return (type(symbol) is int and 2 <= symbol <= 7
            and state in ((1, 4), (4, 4), (4, 1)) and flag is (state[1] == 4)
            and len(board) == 12 and all(type(n) is int for n in board)
            and board[3] == board[11] == 99
            and all(board[p] in (symbol, -1) for p in (0, 1, 2, 8, 9, 10))
            and all(n in (-1, 0) for n in board[4:8]))


def _gem_free(fs, si):
    # 本款已见的十次免费局。连消中的 caw 尚未派发，不能提前计入实收。
    if (not isinstance(fs, dict) or set(fs) != {'as','s','aw','caw','ts'}
            or any(type(fs[k]) is not int for k in ('as','s','ts'))
            or fs['ts'] != 10 or fs['as'] != 0 or not 0 <= fs['s'] <= 10
            or not all(_number(n) and n >= 0 for n in (fs['aw'], fs['caw'], si.get('tw'), si.get('aw')))
            or fs['aw'] > si['aw'] or si.get('tb') != 0 or si.get('tbb') != 0):
        return False
    if si.get('st') == 4:
        return (si.get('sc') == 3 and si.get('nst') == 21 and fs['s'] == 10
                and fs['aw'] == fs['caw'] == 0)
    if si.get('st') not in (21,22) or fs['s'] == 10:
        return False
    if si.get('nst') == 22:
        return si['tw'] == 0 and fs['caw'] > 0
    return (si.get('nst') == (21 if fs['s'] else 1)
            and fs['caw'] == si['tw'] and si['tw'] <= fs['aw'])


def _banquet_free(fs, si):
    # 普通局连消结束才按最终枚数发放。免费局内再触发仍需独立核对。
    if (not isinstance(fs,dict) or set(fs)!={'as','s','aw','m','ts'}
            or any(type(fs[k]) is not int for k in ('as','s','m','ts'))
            or fs['as']!=0 or not 10<=fs['ts']<=70 or fs['ts']%2 or not 0<=fs['s']<=fs['ts']
            or not _number(fs['aw']) or fs['aw']<0 or not _number(si.get('aw')) or fs['aw']>si['aw']
            or not _number(si.get('tw')) or not 0<=si['tw']<=fs['aw']):
        return False
    sc=si.get('sc')
    trigger=type(sc) is int and 4<=sc<=34 and fs['ts']==10+2*(sc-4)
    if si.get('st')==1:
        return (trigger and si.get('nst')==21 and fs['s']==fs['ts']
                and fs['m']==1 and not si['aw'] and not si.get('fstc'))
    counts=si.get('fstc')
    # 普通连消后才触发时，整局累计保留前段奖金，免费累计从零开始。
    # 两项差额由逐局验算按前段实盘独立核对。
    if isinstance(counts,dict) and '4' in counts:
        if type(counts['4']) is not int or counts['4']<=0 or si['aw']<=fs['aw']:
            return False
        counts={k:v for k,v in counts.items() if k!='4'}
        if si.get('st')==4:
            return (not counts and trigger and si.get('nst')==21 and si.get('tb')==0
                    and fs['s']==fs['ts'] and fs['m']==1 and not fs['aw'] and si.get('ssaw')==si['aw'])
    elif fs['aw']!=si['aw']:
        return False
    if (si.get('st') not in (21,22) or si.get('tb')!=0 or not isinstance(counts,dict)
            or not set(counts)<={'21','22'} or '21' not in counts
            or any(type(n) is not int or n<=0 for n in counts.values())):
        return False
    return (counts['21']==fs['ts']-fs['s'] and fs['m']==1+counts.get('22',0)
            and (si['st']!=22 or '22' in counts)
            and si.get('nst')==(22 if si['tw'] else 21 if fs['s'] else 1))


def _incan_uniform_strip(si, board, reel, strip):
    # 五格序列全同，实盘仍可能差一格。按重转列和原表五线逐格核对，
    # 金额仍由独立赔表复算。
    locked = strip[0]
    different = [j for j, symbol in enumerate(board) if symbol != locked]
    if (strip != [locked]*5 or len(different) != 1 or different[0]//3 != reel
            or board != si.get('orl') or si.get('ibs') is not False or si.get('bns') is not None):
        return False
    lines = ([1,4,7], [0,3,6], [2,5,8], [0,4,8], [2,4,6])
    return si.get('wp') == {str(n): line for n, line in enumerate(lines, 1)
                            if all(board[j] == locked for j in line)}


def _spirit_cells(value, si):
    # 百鬼夜行原盘 -3 格在揭晓后全部变为同一个符号。按本款盘面符号范围核对前后两张盘面，不推断生成概率。
    if value is None:
        return True
    if not isinstance(value, dict) or len(value) != 1:
        return False
    symbol, cells = next(iter(value.items()))
    original = si.get('orl')
    return (symbol in {str(n) for n in range(2, 14)} and isinstance(original, list)
            and len(original) == 28 and _positions(cells, 28) and bool(cells)
            and set(cells) == {i for i, n in enumerate(original) if type(n) is int and n == -3}
            and all(type(n) is int and type(si['rl'][i]) is int
                    and si['rl'][i] == (int(symbol) if n == -3 else n) for i, n in enumerate(original)))


def read_extension(game, key, value, si):
    """仅接受指定版本中的具名字段；返回 None 表示仍交由通用协议检查。"""
    size = len(si['rl'])
    if game and game[1] == 'v2' and game[0] in V2_FIELDS:
        board_size, fields = V2_FIELDS[game[0]]
        if game[0] == 'gemstones-gold' and key == 'fs' and value is not None:
            valid = size == board_size and _gem_free(value, si)
        elif game[0] == 'gemstones-gold' and key == 'cgm' and type(value) is int and value > 1:
            # 原包末步 3、4、5 均等于归零列面值之和。仅核对字段关系，不据此生成倍率。
            reels = si.get('mf')
            terminal = ((si.get('st'), si.get('nst')) == (4, 1) or
                        (si.get('st') == 22 and si.get('nst') in (21,1) and _gem_free(si.get('fs'), si)))
            valid = (size == board_size and terminal
                     and type(si.get('gm')) is int and si['gm'] == value
                     and _v2_value('gem_reels', reels, size)
                     and value == sum(reels['v'][j] for j, level in reels['l'].items() if level == 0))
        elif game[0] == 'spirited-wonders' and key == 'msp':
            valid = size == board_size and _spirit_cells(value, si)
        elif game[0] == 'spirited-wonders' and key == 'spc' and type(value) is int and value == 3:
            # 第 302、303 步连续保持 3，分别继续连消和结束。
            valid = size == board_size and si.get('st') == 4 and si.get('nst') in (4, 1)
        elif game[0]=='the-queens-banquet' and key=='csr' and value is not None:
            from banquet_audit import synced_columns
            valid = size==30 and synced_columns(value)
        elif game[0]=='the-queens-banquet' and key=='rs':
            from pg_cascade_fields import banquet_result
            valid = size==30 and banquet_result(value,si)
        elif game[0]=='the-queens-banquet' and key=='fs' and value is not None:
            valid = size==30 and _banquet_free(value,si)
        elif game[0]=='shark-bounty' and key=='fs':
            from shark_free import valid as valid_free
            valid = size==board_size and valid_free(value, si)
        elif game[0]=='shark-bounty' and key=='mfmf' and value is None:
            # 首次入场的空标记也参与重入时的同版配置核对。
            valid = size==board_size and si.get('st')==1 and si.get('nst')==1
        elif game[0]=='shark-bounty' and (key=='mfmf' or (
                key=='nfmf' and value and value==si.get('mfmf'))):
            from shark_free import valid_merged
            valid = size==board_size and valid_merged(value, si)
        elif (game[0]=='incan-wonders' and key in ('ism','ibs','isf','rcl','smr','bns')
              and (si.get('ibs') or si.get('bns') is not None or si.get('st')==3 or si.get('nst')==3)):
            from incan_wonders_audit import valid_bonus
            valid = type(value) is type(si.get(key)) and value == si.get(key) and valid_bonus(si)
        elif game[0]=='incan-wonders' and key=='smr' and value is None:
            valid = size==9 and si.get('ism') is False
        elif game[0]=='incan-wonders' and key in ('rcl','isf','ism','smr') and (
                si.get('rcl',-1)!=-1 or si.get('isf') or si.get('ism') or key=='smr'):
            # 只核对实录的重转字段形状。五格序列的生成和标记含义仍待验证。
            reel, board = si.get('rcl'), si['rl']
            state = (si.get('st'), si.get('nst'))
            strip = si.get('smr')
            valid = (size==9 and type(reel) is int and reel in (0,1,2)
                     and state in ((1,4),(4,4),(4,1))
                     and all(type(v) is int and 2<=v<=7 for v in board)
                     and len({v for j,v in enumerate(board) if j//3!=reel})==1
                     and (si.get('isf') is False or si.get('isf') is True and state==(1,4))
                     and ((si.get('ism') is False and strip is None)
                          or (si.get('ism') is True and state==(4,1)
                              and isinstance(strip,list) and len(strip)==5
                              and all(type(v) is int and 2<=v<=7 for v in strip)
                              and (strip[1:4]==board[reel*3:reel*3+3]
                                   or _incan_uniform_strip(si, board, reel, strip))))
                     and type(value) is type(si.get(key)) and value==si.get(key))
        elif game[0]=='fortune-snake' and key in ('itff','rcs') and (
                si.get('itff') is True or si.get('rcs',0)!=0 or si.get('st')==4 or si.get('nst')==4):
            valid = type(value) is type(si.get(key)) and value == si[key] and _snake_respin(si)
        elif game[0]=='battleground-royale' and key=='smc' and value==5:
            # 普通局也会出现 5。仅接受本版原盘可逐格核对的替换和连消保留位置。
            positions=si.get('smcp')
            original=si.get('orl')
            ordinary=(si.get('st') in (1,4) and si.get('fs') is None
                      and isinstance(original,list) and len(original)==19
                      and isinstance(positions,list) and bool(positions)
                      and all(type(i) is int and 0<=i<19 for i in positions)
                      and len(set(positions))==len(positions)
                      and {i for i,v in enumerate(si['rl']) if v==0}==set(positions)
                      and all(before==after or i in positions
                              for i,(before,after) in enumerate(zip(original,si['rl']))))
            bonus=si.get('st') in (21,22) and isinstance(si.get('fs'),dict) and bool(positions)
            valid=type(value) is int and size==19 and (ordinary or bonus)
        elif game[0]=='win-win-fish-prawn-crab' and key=='fs':
            valid=size==board_size and (value is None or _fish_free(value,si))
        elif game[0]=='gladiators-glory' and key=='fs':
            # 只验原包中已见的十局结构。重触发和派彩生成独立核对。
            amounts=('cmbv','ssaw','pmbv','aw','lwa')
            valid = size==board_size and (value is None or (
                isinstance(value,dict) and set(value)==set(amounts)|{'as','s','ts'}
                and all(type(value[k]) is int for k in ('as','s','ts'))
                and value['as']==0 and value['ts']==10 and 0<=value['s']<=10
                and all(_number(value[k]) and value[k]>=0 for k in amounts)
                and (si.get('st') in (21,22) or si.get('nst')==21)))
        elif game[0]=='gladiators-glory' and key=='cwsp':
            # 本款连消回包将位置映射到新盘的 20 号符号。保留原映射，计奖和移位生成另验。
            valid = size == board_size and (value is None or (
                isinstance(value,dict) and len(value)<=size and
                all(k in {str(i) for i in range(size)} and type(pos) is int
                    and 0<=pos<size and si['rl'][pos]==20 for k,pos in value.items())
                and len(set(value.values()))==len(value)))
        elif game[0] == 'butterfly-blossom' and key == 'rl3x5':
            visible = [n for i, n in enumerate(si['rl']) if i % 4]
            valid = (size == 20 and isinstance(value, list) and value == visible
                     and all(type(n) is int and 0 <= n <= 8 for n in value))
        elif game[0] == 'butterfly-blossom' and key == 'wp3x5':
            valid = size == 20 and value is None
        elif game[0] == 'butterfly-blossom' and key == 'nswl':
            valid = size == 20 and (value is None or (isinstance(value, list)
                    and all(isinstance(pair, list) and len(pair) == 2 and type(pair[1]) is int
                            and pair[1] == 1 for pair in value)
                    and _positions([pair[0] for pair in value], size)))
        elif game[0] == 'mr-hallow-win' and key == 'mhf':
            valid = size == 20 and _halloween_replacements(value, si)
        elif game[0] == 'lucky-clover-riches' and key in ('nwpl', 'usf', 'nus'):
            valid = size == 30 and _clover_positions(key, value, si)
        elif game[0]=='queen-of-bounty' and key in ('cbf','fs'):
            valid = size == 20 and _queen_bonus(key,value,si)
        elif game[0] == 'zombie-outbreak' and key == 'fs':
            valid = size == 22 and _outbreak_free(value, si)
        elif game[0] == 'lucky-clover-riches' and key == 'fs':
            valid = size == 30 and _clover_free(value, si)
        elif game[0]=='mask-carnival' and key=='snw':
            valid = size==20 and _mask_ways(value,si.get('wp'))
        elif game[0] == 'galactic-gems' and key == 'ewp':
            block, wins = si.get('blk'), si.get('wp')
            valid = value is None or (size == 25 and (si.get('st'), si.get('nst')) == (4, 21)
                    and isinstance(block, dict) and block.get('bp') == [] and _positions(block.get('up'), size)
                    and isinstance(wins, dict) and all(_positions(v, size) for v in wins.values())
                    and _positions(value, size) and isinstance(si.get('bns'), dict) and isinstance(si['bns'].get('ll'), dict)
                    and len(value) == si['bns']['ll'].get('p')
                    and set(value) <= {p for cells in wins.values() for p in cells})
        elif fields.get(key) == 'reel_gem_bonus':
            from pg_reel_fields import galactic_gems_bonus
            valid = size == board_size and galactic_gems_bonus(value, si)
        elif fields.get(key) == 'aztec_multiplier':
            from pg_four_free import aztec_multiplier
            valid = size == board_size and aztec_multiplier(value, si)
        elif key == 'fs' and fields.get(key) in ('circus_free', 'phoenix_free', 'jewels_free', 'love_free', 'leprechaun_free'):
            from pg_four_free import free_value
            valid = size == board_size and free_value(fields[key], value, si)
        elif fields.get(key) == 'love_multipliers' and si['st'] == 2 and isinstance(si.get('fs'), dict):
            from pg_four_free import love_reels
            valid = size == board_size and love_reels(value)
        elif key in fields:
            fits = size in board_size if isinstance(board_size,tuple) else size == board_size
            spec = fields[key]
            if isinstance(spec,str) and spec.startswith(('ninja_','candy_','qilin_scatter_','cleopatra_')):
                from pg_bonus_fields import valid_field
                valid = fits and valid_field(spec, value, si)
            else:
                valid = fits and _v2_value(spec, value, size)
            if valid and fields[key] == 'bonus_wild' and value['m'] == 15:
                # 本款原版规则只在免费局提供第五档倍率。
                valid = isinstance(si.get('fs'), dict) and si.get('st') in (21,22)
        else:
            return None
    elif game == ('gem-saviour', 'v2'):
        if key in ('hr', 'sp', 'mk', 'm', 'rlc', 'ss'):
            valid = value is None or _gem_object(key, value, size)
        elif key in ('raw', 'cw'):
            valid = value is None or _number(value)
        elif key == 'rid':
            # 引用有时指向本局较早的续步。只保存引用关系，不将原站长编号写入本地会话。
            valid = type(value) is int and 0 <= value < 2**63
            if valid:
                relation = ('zero' if value == 0 else 'current' if str(value) == str(si.get('sid'))
                            else 'parent' if str(value) == str(si.get('psid')) else 'previous')
                return '_rid_source', relation
        else:
            return None
    elif game == ('buffalo-win','v2') and key in ('acw','ix','s','bsc','bwsc','scs','lrs','rs','fs'):
        valid = _buffalo_field(key, value, size)
    elif game == ('mermaid-riches','v2') and key == 'fs':
        valid = _mermaid_free(value,si)
    elif game == ('totem-wonders', 'v2') and key in ('crm', 'clm', 'cm', 'hdswf'):
        # 保存本款十二格盘面的原始状态。这里仅检查样本结构，派彩另行复算。
        if key in ('crm', 'clm'):
            valid = isinstance(value, list) and len(value) == 3 and all(
                type(n) is int and n in (0, 1, 2, 3, 5) for n in value)
        elif key == 'cm':
            valid = type(value) is int and value in (0, 1, 2, 3, 4, 5, 6, 9, 10, 15, 25)
        else:
            valid = value is False
        valid = size == 12 and valid
    elif game == ('honey-trap-of-diao-chan', 'v2') and key == 'rs' and (
            (si['st'] == 1 and si['nst'] in (41,42,43)) or (si['st'] in (41,42,43) and si['nst'] == 1)):
        valid = _diao_bonus(value, si)
    elif game == ('raider-janes-crypt-of-fortune', 'v2') and key == 'nswp':
        valid = value is None or _positions(value, size)
    elif game == ('opera-dynasty', 'v2'):
        if key == 'ft':
            valid = type(value) is int and 0 <= value <= 255
        elif key == 'fs':
            valid = _opera_free(value, si)
        elif key == 'oguf':
            wilds = value.get('rwp') if isinstance(value, dict) else None
            top = si.get('torl')
            valid = value is None or (isinstance(wilds, dict) and set(value) == {'rwp'}
                    and bool(wilds) and set(wilds) <= {'0', '1'} and isinstance(top, list)
                    and any(wilds.values()) and _positions(wilds.get('0', []), len(top))
                    and _positions(wilds.get('1', []), size))
        else:
            return None
    else:
        return None
    if not valid:
        raise ValueError('回合包含未识别的字段结构 ' + key)
    return key, value
