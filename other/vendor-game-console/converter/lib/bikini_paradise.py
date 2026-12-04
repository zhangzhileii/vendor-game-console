"""本版比基尼天堂的原生线图、赔付表与免费局建模。"""
from hashlib import sha256
from io import BytesIO
import json
import re

from PIL import Image
from symbol_ways import common_model, require
from ways_engine import require_sample

FAMILY = 'bikini-stacked-wild-lines'
MAIN = '/69/assets/main/index.94647.js'
RULES = '/69/203d9410df.0c2f9.json'
PAYOUT = '/69/daacc88641.2adcc.json'
CSS = '/69/fb84d129f0.5db61.css'
LINES = '/69/393bc3eb2e.3df7f.png'
SOURCES = {
    MAIN:'d727b5c5947b789e3132fb2216738babab378a9bb8b3a31a5abc082b5336267d',
    RULES:'6e8b145280a3c094990094a2c02724fd54d1085ba5c867d3397063eec0631fb7',
    PAYOUT:'cbbd382fa0f5b341341d74e8a6fc94f079f175549263c6a6f9b52e12e99c7f1c',
    CSS:'63fd442f37f3801c6b73c281e8117d9c8e2cb278aa410de4687301dfc94f3418',
    LINES:'d84cea1c96ef00d858df4005b3fad86b46c0ac1562524cb0971935c19ceee14a',
}
SYMBOLS=('h_surfboard','h_cocktail','h_sunglasses','h_starfish','h_towel','l_a','l_k','l_q','l_j','l_10')
FEATURES=('固定25线普通中奖','普通完整叠 Wild 列乘数','免费局叠 Wild 推满与派彩','三个 Scatter 触发8次免费并结清',
          '四个 Scatter 触发12次免费','五个 Scatter 触发20次免费','免费局再次触发','全盘 Wild 总注5000倍')

def matches(identity,wording):
    clauses=('Bikini Paradise is a 5-reel, 4-row','25 bet lines (fixed)','8, 12 or 20 free spins respectively',
             'will be nudged into its reels fully','5000x of the total bet')
    return identity==('bikini-paradise','v4') and all(clause in wording for clause in clauses)

def materials(directory,manifest):
    data={}
    for path,digest in SOURCES.items():
        rows=[a for a in manifest['assets'] if a['path']==path]
        require_sample(rows,'缺少本版比基尼天堂原件 '+path)
        require(len(rows)==1 and rows[0]['source_sha256']==digest, '比基尼天堂原件版本已改变 '+path)
        data[path]=(directory/rows[0]['file']).read_bytes()
        if path == LINES:
            # 导出器会把原线图无损转换为 Adam7。核对实际图面及原图来源。
            with Image.open(BytesIO(data[path])) as atlas:
                require(atlas.size==(1000,33) and sha256(atlas.convert('RGBA').tobytes()).hexdigest()==
                        'd95e22d629fb26af746a2093edf727b01f62e425980925a235523f3268d8a3e0',
                        '比基尼天堂25线图的实际像素与原版不同')
        else:
            require(sha256(data[path]).hexdigest()==digest,'比基尼天堂原件内容或哈希不同 '+path)
    tabs=json.loads(data[PAYOUT])['data']
    keys=tabs[-1]['segment_content'][0]['content']
    require(keys==['paytable_payline payline_'+str(i).zfill(2) for i in range(1,26)], '原版25线的显示顺序不符')
    symbols=tabs[0]['segment_content'][0]['content'][1:]
    names=[row['icon']['img_src'][0].split()[-1] for row in symbols]
    require(tuple(names)==SYMBOLS, '普通符号与原赔付表对应关系变化')
    paytable={icon:{int(k):int(v) for entry in row['value']['table'] for k,v in entry.items()}
              for icon,row in enumerate(symbols,3)}
    positions={}
    sprites=re.findall(r'\.paytable_payline\.payline_(\d+)\{background-position:-(\d+)px -(\d+)px;height:(\d+)px;min-height:\d+px;min-width:\d+px;width:(\d+)px',data[CSS].decode())
    image=Image.open(BytesIO(data[LINES])).convert('RGBA')
    require(image.size==(1000,33) and len(sprites)==25,'原版线图图集或25个格位尺寸变化')
    for name,x,y,h,w in sprites:
        x,y,h,w=map(int,(x,y,h,w))
        line=[]
        for col in range(5):
            lit=[row for row in range(4) if image.getpixel((x+(2*col+1)*w//10,y+(2*row+1)*h//8))==(255,255,255,255)]
            require(len(lit)==1,'原版线图没有唯一亮格')
            line.append(col*4+lit[0])
        positions[int(name)]=line
    require(set(positions)==set(range(1,26)) and len(set(map(tuple,positions.values())))==25,'原版线图缺项或重复')
    return paytable,[positions[i] for i in range(1,26)]

def paid_rounds(steps):
    groups = []
    for step in steps:
        if step['st'] == 1 or not groups:
            groups.append([])
        groups[-1].append(step)
    return groups


def supported_round(group):
    first = group[0]
    if first['st'] != 1 or first.get('_same_parent') is not False or first['tb'] <= 0:
        return False
    if first['nst'] == 1:
        return len(group) == 1
    if (len(group) != 9 or first['nst'] != 2 or first.get('sc') != 3
            or first['orl'].count(1) != 3 or first.get('fs') != {'s': 8, 'ts': 8, 'nosa': 8}):
        return False
    for i, step in enumerate(group[1:], 1):
        fs = step.get('fs') or {}
        if (step['st'] != 2 or step['nst'] != (2 if i < 8 else 1)
                or step.get('_same_parent') is not True or step['tb'] != 0
                or (step['ml'], step['cs']) != (first['ml'], first['cs'])
                or fs.get('ts') != 8 or fs.get('s', 0) != 8 - i or fs.get('nosa', 0)):
            return False
    return True


def round_fingerprint(group):
    # 比较整局原盘和推满后的终盘，不依赖期号、余额或下注档位。
    return tuple((s['st'], s['nst'], tuple(s['orl']), tuple(s['rl'])) for s in group)


def holdout_evidence(steps, split):
    seen = {round_fingerprint(group) for group in paid_rounds(steps[:split])}
    totals = dict(held_rounds=0, repeated=0, winning=0, zero=0, incomplete=0)
    for group in paid_rounds(steps[split:]):
        totals['held_rounds'] += 1
        if not supported_round(group):
            totals['incomplete'] += 1
            continue
        key = round_fingerprint(group)
        if key in seen:
            totals['repeated'] += 1
            continue
        seen.add(key)
        outcome = 'winning' if any(s['tw'] > 0 for s in group) else 'zero'
        totals[outcome] += 1
    return totals


def holdout_gaps(steps, split):
    counts = holdout_evidence(steps, split)
    gaps = []
    if counts['incomplete']:
        gaps.append('留出段含未核实父局、未结清或本版未证明的奖励分支。')
    if not counts['winning'] or not counts['zero']:
        gaps.append('剔除与开发段或留出内部重复的整局后，还需独立的有奖和零奖闭合原局。')
    return gaps


def training_gaps(steps):
    gaps=[]
    if not any(s['st']==1 and s.get('wp') for s in steps):
        gaps.append('请补普通付费线奖。')
    if not any(s['st']==2 and s.get('rwm') and s.get('wp') for s in steps):
        gaps.append('请保留免费期 Wild 推满后的线奖。')
    groups = paid_rounds(steps)
    if any(not supported_round(group) for group in groups):
        gaps.append('开发段含未核实父局、未结清或本版未证明的奖励分支。')
    if not any(len(group) == 9 and supported_round(group) for group in groups):
        gaps.append('缺少从三个 Scatter 的付费起点、同一父局八步免费到返回普通盘的完整证据。')
    return gaps

def compile_family(steps,gameinfo,tables,wording,split,*,directory,manifest,line_sources=None):
    from emitter import audit_native_steps
    require(matches(('bikini-paradise','v4'),wording),'比基尼天堂原始规则身份不符')
    require_sample(0<split<len(steps) and steps[split]['st']==1,'有奖和零奖留出需从新局起点开始')
    train=steps[:split]
    issues=training_gaps(train)+holdout_gaps(steps,split)
    require_sample(not issues,' '.join(issues))
    require(gameinfo['mxl']==25,'原初始化固定25线不符')
    paytable,lines=materials(directory,manifest)
    model=common_model(gameinfo,train)
    model['independent_holdout_rounds'] = holdout_evidence(steps, split)
    model.update(implementation='bikini_paradise',family=FAMILY,width=5,height=4,base_bet=25,paytable=paytable,lines=lines)
    for name,st in (('paid_reels',1),('free_reels',2)):
        model[name]=[[s['orl'][i:i+4] for s in train if s['st']==st] for i in range(0,20,4)]
    cases={mode:set() for mode in FEATURES}
    parent=0
    trigger_count=None
    for s in steps:
        if s['st']==1:
            parent+=1
            trigger_count=s.get('sc',0) if s['nst']==2 else None
        flags=(s['st']==1 and s.get('wp'), s['st']==1 and s.get('rwm') and s.get('wm',1)>1 and s['tw']>0,
               s['st']==2 and s.get('rwm') and s['tw']>0, trigger_count==3 and s['st']==2 and s['nst']==1,
               trigger_count==4 and s['st']==2 and s['nst']==1,trigger_count==5 and s['st']==2 and s['nst']==1,
               s['st']==2 and s.get('sc',0)>=3,len(s.get('rwm') or ())==5)
        for name,occurs in zip(FEATURES,flags):
            if occurs:cases[name].add(parent)
    model['feature_inventory']=dict(declared=list(FEATURES),examples={key:sorted(value) for key,value in cases.items()},rules_sha256=[SOURCES[RULES]])
    model['gaps']=['补抓'+name+'的触发、完整回包与钱包结算。' for name in FEATURES[4:] if not cases[name]]
    model['gaps'].extend(['五轴同线全 Wild 及三个 Scatter 同时出现线奖的原版记账尚待核实。',
                         '版本已说明下注档位；原版转轴权重与长期中奖概率未经验证。'])
    return model,audit_native_steps(model,steps,split)
