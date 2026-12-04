"""丧尸大作战，按同版主脚本的转盘格号和本版赔付表核对。"""
from hashlib import sha256
from fixed_summoning_lines import require
from ways_engine import require_sample

FAMILY='alarm-wheel-count'
MAIN='2d8ab9d8a97ff8bc3c791f65a78d7c634575a2726c8c3ddf8753c698dd48cbe3'
WHEEL=[50,5,8,10,5,20,15,5,8,10,5,8,15,5,8,10,5,20,15,5,8,10,5,15]
GAPS=['新局权重是样本估计。购买、封顶、免费再触发和五枚以上散布待实录。']


def matches(identity,wording):
    return identity==('zombie-blasters','v4') and all(k in wording for k in (
        '8 or more matching symbols','Multiplier Wheel','x5 to x50','10 free spins','5 more free spins','20 base bet'))


def training_gaps(train):
    gaps=[]
    if not any(s.get('swv') for s in train):gaps.append('需警报转盘揭示及结算')
    if not any(s['st']>=21 and s['nst']==1 for s in train):gaps.append('需免费局完整结束')
    if not any(s.get('ctgm') and s.get('gm',0)>s['ctgm'] for s in train):gaps.append('需免费局新增倍率叠加')
    return gaps


def build(steps,info,tables,split,directory,manifest,line_sources):
    train=steps[:split]
    gaps=training_gaps(train)
    require_sample(not gaps,'。'.join(gaps))
    assets=[s for s in manifest['assets'] if s['path'].startswith('/2075272/assets/main/index.') and s['path'].endswith('.js')]
    require(len(assets)==1 and assets[0]['source_sha256']==MAIN,'需核实本版转盘主脚本')
    raw=(directory/assets[0]['file']).read_bytes()
    require(sha256(raw).hexdigest()==MAIN and ('['+','.join(map(hex,WHEEL))+']').encode() in raw,'转盘格号与主脚本不符')
    scatter=[s['feature_payouts']['paytable_symbol_lang'] for s in line_sources if s.get('feature_payouts',{}).get('paytable_symbol_lang')]
    pay=[t for t in tables if len(t)==9 and all(all(str(i) in row for i in range(8,31)) for row in t)]
    require(len(scatter)==len(pay)==1 and [scatter[0][str(i)] for i in (4,5,6)]==[60,100,2000],'缺本版散布及九种普通符号赔付表')
    def reels(st):return [[s['orl'][5*i:5*i+5] for s in train if s['st']==st] for i in range(6)]
    drops=[[n for s in train if s.get('rns') for n in s['rns'][i]] for i in range(6)]
    require_sample(all(drops),'需各列补位样本')
    return dict(schema=1,family=FAMILY,implementation='zombie_blasters',width=6,height=5,base_bet=20,
                coins=info['cs'],levels=info['ml'],flags={k:train[0][k] for k in ('pf','wk','wt')},
                win_thresholds=[info['wt'][k] for k in ('mw','bw','mgw','smgw')],
                paytable={str(i):row for i,row in enumerate(pay[0],2)},paid=reels(1),free=reels(21),
                drops=drops,wheel=WHEEL,scatter=scatter[0],gaps=GAPS)


def compile_family(steps,gameinfo,tables,wording,split,*,directory,manifest,line_sources):
    from emitter import audit_native_steps
    model=build(steps,gameinfo,tables,split,directory,manifest,line_sources)
    return model,audit_native_steps(model,steps,split)
