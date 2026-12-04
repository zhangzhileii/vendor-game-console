"""钞级表情包 v2 的盘面与结算复算。免费阶段使用原回包倍数。"""
import hashlib
import json
from decimal import Decimal
from pathlib import Path

from symbol_touch import groups
from symbol_ways import audit_step, decimal, require


PAYOUT = '/114/b978e8a0b1.3f501.json'
PAYOUT_DIGEST = '1b553d832be0e210cc40bf2747e2f66b2937fb57fcf5916ecc0208d299e8c7a0'
SYMBOLS = ('h_heart','h_cool','h_smile','h_doge','l_bomb','l_beer','l_cleaver','l_poop')


def symbol_values(directory,manifest):
    assets = [item for item in manifest['assets'] if item['path']==PAYOUT]
    require(len(assets)==1,'缺少本版钞级表情包的完整符号表。')
    content = (Path(directory)/assets[0]['file']).read_bytes()
    require(hashlib.sha256(content).hexdigest()==PAYOUT_DIGEST,'钞级表情包原版符号表已变化。')
    rates = {}
    for section in json.loads(content)['data']:
        for table in section.get('segment_content',[]):
            if table['id'] not in ('payout_table_01','payout_table_02'):
                continue
            sizes = list(map(int,table['core']['key']))
            for row in table['content']:
                icon = row['img_src'].split()[-1]
                require(icon in SYMBOLS and len(sizes)==len(row['value']),'原版图标或赔率档位无法核对。')
                rates[SYMBOLS.index(icon)+2] = dict(zip(sizes,map(Decimal,row['value'])))
    require(len(rates)==8,'未收齐本款八种普通符号的赔率。')
    return rates


def verify_clusters(steps,split,directory,manifest):
    rates = symbol_values(directory,manifest)
    checked = []
    for i,step in enumerate(steps):
        board = step['rl']
        require(len(board)==36 and all(type(v) is int and 0<=v<=9 for v in board),'未知的钞级表情包盘面。')
        expected,odds = {},{}
        unit = decimal(step['cs'])*step['ml']
        for symbol,table in rates.items():
            wins = sorted(group for group in groups([j for j,v in enumerate(board) if v in (0,symbol)],6,36)
                          if len(group)>=5 and any(board[j]==symbol for j in group))
            if wins:
                expected[str(symbol)] = wins
                odds[str(symbol)] = sorted(table[len(group)] for group in wins)
        positions = {k:sorted(sorted(group) for group in v) for k,v in (step.get('wp') or {}).items()}
        observed = {k:sorted(map(decimal,v)) for k,v in (step.get('rwsp') or {}).items()}
        base = unit*sum(sum(v) for v in odds.values())
        mult = step.get('gml')
        require(type(mult) is int and mult>0,'缺少本步有效倍率。')
        require(step['st'] in (1,4,21,22) and step['nst'] in (1,4,21,22),'未知的钞级表情包回合状态。')
        paid = Decimal(0) if step['nst'] in (4,22) else base*mult
        fields = {'wp':expected==positions,'rwsp':odds==observed,'stw':base==decimal(step['stw']),
                  'tw':paid==decimal(step['tw'])}
        if step['st'] in (1,4):
            fields['gml'] = mult==max(1,2*board.count(0))
        checked.append(audit_step(i,split,step,paid,[k for k,ok in fields.items() if not ok]))
    return checked
