"""按《水果丛林》同版主脚本的支付线和神秘箱规则核对本次盘面。"""
import hashlib
import re
from decimal import Decimal

from symbol_ways import audit_step, decimal
from ways_engine import require_sample

from symbol_ways import require


MAIN_SHA256 = '7431a41cbce9e9d7a2c26bd02806ab71035a93f9f7dede48c91e7e0c956c2622'


def paylines(directory, manifest, table):
    assets = [item for item in manifest['assets'] if
              re.fullmatch(r'/40/assets/main/index[.\w-]*\.js', item['path'])]
    require(len(assets) == 1 and assets[0].get('source_sha256') == MAIN_SHA256,
            '水果丛林的主脚本版本或编号有变，请重新核对同版线图及符号枚举')
    data = (directory / assets[0]['file']).read_bytes()
    require(hashlib.sha256(data).hexdigest() == MAIN_SHA256, '水果丛林线图脚本与原件摘要不符')
    source = data.decode('utf-8')
    constants = source.partition("'GameConstant':[function")[2].partition('},{}]')[0]
    # PAYOUT_VALUES 的十项和客户端枚举同序。前三项分别是 Wild、Scatter 和神秘箱的说明。
    charts = {}
    for row, length, amount in re.findall(r"(\w+)\['([345])'\]=(0x[0-9a-f]+);", constants):
        chart = charts.setdefault(row, {})
        require(length not in chart, '水果丛林原脚本中的符号赔率出现重复')
        chart[length] = int(amount, 16)
    require('=[T,H,P,S,K,C,L,E,b,X]' in constants and
            [charts.get(row) for row in ('S','K','C','L','E','b','X')] ==
            [table.get(icon) for icon in range(3,10)], '水果丛林原版赔付表和主脚本的符号赔率不一致')
    module = source.partition("'WinPaylineController':[function")[2].partition('},{}]')[0]
    matches = re.findall(r"\[\[cc\['v2'\]\(.*?\]\]", module)
    require(len(matches) == 1, '原版主脚本中的二十条线图不唯一')
    points = [(int(x, 0), int(y, 0)) for x, y in re.findall(
        r"cc\['v2'\]\((-?0x[0-9a-f]+),(-?0x[0-9a-f]+)\)", matches[0])]
    require(len(points) == 140, '原本每条支付线应包含左右端点和五个卷轴坐标')
    # 该脚本的三排中心取值为 615..752、314..506、68..205。线内的美术偏移仍属于同一排。
    ranges = [(615,752), (314,506), (68,205)]
    lines = []
    for start in range(0, 140, 7):
        points_on_line = points[start:start+7]
        require([x for x, _ in points_on_line] == [-525,-420,-210,0,210,420,525],
                '水果丛林支付线中心点和五轴的位置不符')
        rows = []
        for _, y in points_on_line[1:6]:
            row = [i for i,(low,high) in enumerate(ranges) if low <= y <= high]
            require(len(row) == 1, '水果丛林支付线坐标没有落在三行内')
            rows.append(row[0])
        lines.append([col*3 + row for col,row in enumerate(rows)])
    require(len(set(map(tuple, lines))) == 20, '水果丛林原版二十条线出现重复')
    return lines


def paid_fields(step, table, lines, unit):
    from original_payout_audit import fixed_lines, total

    board = step['rl']
    before = step.get('orl') or board
    require(all(isinstance(grid, list) and len(grid) == 15 and
                all(type(icon) is int and 0 <= icon <= 9 for icon in grid) for grid in (before, board)),
            '水果丛林盘面尺寸或符号超出当前版本')
    require(all(board[pos] != 0 for pos in (0,1,2,12,13,14)), '原版仅允许第 2、3、4 轴出现 Wild')
    boxes = [i for i, icon in enumerate(before) if icon == 2]
    reveal = step.get('c')
    if boxes:
        require(5 <= len(boxes) <= 10 and isinstance(reveal, dict) and
                isinstance(reveal.get('cp'), list) and all(type(i) is int for i in reveal['cp']) and
                sorted(reveal['cp']) == boxes and type(reveal.get('cs')) is int and
                reveal['cs'] in table, '水果丛林神秘箱的位置、数量或揭示的水果无法和原盘面核对')
        projected = [reveal['cs'] if icon == 2 else icon for icon in before]
    else:
        require(not reveal, '水果丛林从未出现神秘箱的盘面收到了揭示记录')
        projected = before
    require(projected == board, '水果丛林神秘箱揭示后的盘面与原回包不符')
    # 这一版本不单独发送 rwsp，每条线的位置和金额均由静态线图、符号表独立计算。
    fields = fixed_lines(board, lines, table, unit, 0)
    return {'wp': fields['wp'], 'lw': fields['lw']}, total(fields['lw'])



FAMILY = 'jungle-fixed-lines-sticky-fruit'
GAPS = ['卷轴和玩法频率使用本地模型。厂商权重、RTP、最高派彩截断的实际回包尚未核实。']
EXPECTED_FLAGS = {'pf': 1, 'wt': 'C', 'wk': '0_C'}
FREE_AWARDS = {3: 8, 4: 10, 5: 15}


def matches(identity, wording):
    clues = ('Jungle Delight is a 5-reel, 3-row', '20 bet lines (fixed)',
             'Wild symbol appears on reels 2, 3 and 4 only', '5 to 10 Mystery Box symbols',
             '8, 10 or 15 free spins respectively', 'in the middle of the 3rd reel',
             'transformed into a sticky symbol', '15000')
    return identity == ('jungle-delight', 'v4') and all(text in wording for text in clues)


def training_gaps(steps):
    if not any(s['st'] == 2 and s['nst'] == 1 for s in steps):
        return ['水果丛林建模需要从本款 Scatter 触发、中央黏格扩展到免费局最终结算的完整记录。']
    return []


def _validate_board(board):
    require(isinstance(board, list) and len(board) == 15 and
            all(type(icon) is int and 0 <= icon <= 9 for icon in board), '水果丛林五轴三行盘面无法核对')
    require(all(board[pos] != 0 for pos in (0,1,2,12,13,14)), '水果丛林仅第 2–4 轴允许 Wild')


def _paid_state(step, amount):
    count = step['rl'].count(1)
    require(count <= 5, '水果丛林 Scatter 数量超出原版已声明范围')
    award = FREE_AWARDS.get(count, 0)
    if not award:
        require(step['nst'] == 1 and not step.get('fs'), '水果丛林付费盘与免费触发状态不符')
        return None
    require(step['nst'] == 2 and step.get('fs') == {'s':award,'ts':award,'ss':{},'ssp':{}},
            '水果丛林 Scatter 数量、免费次数或初始黏格情况不符')
    require(not step.get('c'), '水果丛林同时揭箱并触发免费，需核对同款原始组合展示和状态')
    return dict(left=award, initial=award, stake=(step['cs'],step['ml']),
                fruit=None, held=[], free_win=Decimal(0), paid_win=amount)


def _free_fields(step, state, table, lines, unit):
    from original_payout_audit import fixed_lines, total

    require(state is not None and step.get('st') == 2 and state['left'] > 0,
            '水果丛林免费旋转未找到同局的完整触发盘')
    require((step['cs'],step['ml']) == state['stake'] and not step.get('c') and
            step['tb'] == step['tbb'] == 0, '水果丛林免费局投注或开箱状态不符')
    final = step['rl']
    original = step.get('orl') or final
    _validate_board(original)
    require(all(icon not in (1,2) for board in (original,final) for icon in board),
            '水果丛林免费局不应出现 Scatter 和神秘箱')
    fruit = final[7]
    held = state['held']
    require(fruit in table and all(original[pos] == state['fruit'] for pos in held),
            '水果丛林免费局原盘面与上一步已锁定的水果不符')
    require(bool(step.get('orl')) == bool(held), '水果丛林此前的黏格与回包原盘面不符')
    next_board = [fruit if i in held or i == 7 else value for i, value in enumerate(original)]
    require(next_board == final, '水果丛林免费局出现了原版黏格以外的盘面变化')
    next_held = [i for i, value in enumerate(next_board) if value == fruit]
    fs = step.get('fs')
    require(isinstance(fs, dict), '水果丛林免费局缺少本步黏格与结算')
    symbols = {'ssa':fruit}
    positions = {'sspa':next_held}
    if held:
        symbols['ssb'] = state['fruit']
        positions['sspb'] = held
    require(fs.get('ss') == symbols and fs.get('ssp') == positions,
            '水果丛林免费局揭示的水果或新旧黏格位置与盘面不符')
    fields = fixed_lines(final, lines, table, unit, 0)
    amount = total(fields['lw'])
    state['left'] -= 1
    state['held'],state['fruit'] = next_held,fruit
    state['free_win'] += amount
    require(fs.get('ts') == state['initial'] and fs.get('s',0) == state['left'] and
            step['nst'] == (2 if state['left'] else 1), '水果丛林免费局次数或结束状态不符')
    require(decimal(fs.get('aw',0)) == state['free_win'], '水果丛林免费局累计派彩与逐线之和不符')
    return {'wp':fields['wp'], 'lw':fields['lw']},amount


def audit_history(steps, table, lines, split):
    state = None
    result = []
    for index, step in enumerate(steps):
        require(all(step.get(k) == v for k,v in EXPECTED_FLAGS.items()), '水果丛林出现未验证的游戏模式')
        _validate_board(step['rl'])
        unit = decimal(step['cs']) * step['ml']
        require(unit > 0, '水果丛林的投注档位无效')
        if step['st'] == 1:
            require(state is None, '水果丛林上一局免费旋转尚未结算')
            require(decimal(step['tb']) == decimal(step['tbb']) == unit*20,
                    '水果丛林付费局的币值、级别、二十条线和扣注不符')
            fields,amount = paid_fields(step, table, lines, unit)
            state = _paid_state(step, amount)
            cumulative = amount
        else:
            fields,amount = _free_fields(step, state, table, lines, unit)
            cumulative = state['paid_win'] + state['free_win']
            if not state['left']:
                state = None
        require(cumulative < unit*20*15000, '水果丛林达到原版最高派彩，需同局核对截断与剩余免费次数')
        ge = [2 if step['nst']==2 else 3 if step.get('c') else 1, 11]
        fields.update(tw=amount, aw=cumulative, np=amount-decimal(step['tb']), ge=ge)
        differences = []
        for k,v in fields.items():
            if isinstance(v,Decimal):
                equal = step.get(k) is not None and decimal(step[k]) == v
            elif isinstance(v,dict):
                equal = (step.get(k) or {}) == v
            else:
                equal = step.get(k) == v
            if not equal:
                differences.append(k)
        result.append(audit_step(index,split,step,amount,differences))
    require_sample(state is None, '水果丛林免费奖励尚未结清，保留本窗直至回到付费盘面')
    return result


def build_model(training, gameinfo, table, lines):
    require_sample(training and training[0]['st'] == 1 and training[-1]['nst'] == 1,
                   '水果丛林建模需要完整付费局及其免费奖励链')
    for gap in training_gaps(training):
        require_sample(False, gap)
    require(gameinfo.get('mxl') == 20, '水果丛林初始化基础注数应为二十')
    model = dict(schema=1, family=FAMILY, implementation='jungle_delight', width=5, height=3, base_bet=20,
                 coins=gameinfo['cs'], levels=gameinfo['ml'], flags=dict(EXPECTED_FLAGS),
                 win_thresholds=[gameinfo['wt'][k] for k in ('mw','bw','mgw','smgw')],
                 max_win_multiple=15000, paytable=table, lines=lines)
    for name,phase in (('paid_reels',1),('free_reels',2)):
        # 普通随机盘与揭箱独立建模，不把已经揭示出的中奖盘面当作转轴生成输入。
        boards = [s.get('orl') or s['rl'] for s in training if s['st']==phase and not s.get('c')]
        require_sample(boards, '水果丛林本款开发段缺少未揭箱普通盘或免费盘')
        model[name] = [[board[start:start+3] for board in boards] for start in range(0,15,3)]
    return model



def feature_inventory(steps, sources):
    labels = ('固定线中奖','Wild 替代中奖','神秘箱揭示','3 Scatter 触发 8 次','4 Scatter 触发 10 次',
              '5 Scatter 触发 15 次','中央黏格揭示','新增黏格保留至下一转','15000 倍封顶')
    found = {key:set() for key in labels}
    number = 0
    for step in steps:
        if step['st'] == 1:
            number += 1
        lines = (step.get('wp') or {}).values()
        if any(lines):
            found['固定线中奖'].add(number)
        if any(step['rl'][i] == 0 for positions in lines for i in positions):
            found['Wild 替代中奖'].add(number)
        if step.get('c'):
            found['神秘箱揭示'].add(number)
        if step['st'] == 1 and step['nst'] == 2:
            scatters = step['rl'].count(1)
            found[f'{scatters} Scatter 触发 {FREE_AWARDS[scatters]} 次'].add(number)
        if step['st'] == 2:
            positions = step['fs']['ssp']
            symbols = step['fs']['ss']
            if symbols.get('ssa') == step['rl'][7]:
                found['中央黏格揭示'].add(number)
            if any(i != 7 for i in positions.get('sspb',[])):
                found['新增黏格保留至下一转'].add(number)
    # 原版封顶规则已声明，未复验截断和结束前保留其示例为空。
    return dict(declared=list(labels),examples={k:sorted(v) for k,v in found.items()},
                rules_sha256=sorted({r['sha256'] for r in (sources or []) if r.get('rules') and r.get('sha256')}))


def compile_family(steps, gameinfo, tables, wording, split, *, directory, manifest, line_sources=None):
    from emitter import audit_native_steps
    from original_payout_audit import symbol_table

    require(matches(('jungle-delight','v4'),wording),'水果丛林原版规则或固定支付线声明有变')
    require_sample(0 < split < len(steps) and steps[split]['st'] == 1,
                   '水果丛林开发段和独立留出段必须按整个付费局分开')
    table = symbol_table(tables,range(3,10))
    lines = paylines(directory,manifest,table)
    python_rows = audit_history(steps,table,lines,split)
    first = next((row for row in python_rows if row['differences'] or not row['capture_wallet_matches']),None)
    if first:
        require(False, f"水果丛林第 {first['step']} 步派彩或余额不符：{first['differences']}")
    model = build_model(steps[:split],gameinfo,table,lines)
    # 同一组原件同时由 Python 和实际发行的 TypeScript 内核独立算奖。
    audit = audit_native_steps(model,steps,split)
    model['feature_inventory'] = feature_inventory(steps,line_sources)
    return model,audit
