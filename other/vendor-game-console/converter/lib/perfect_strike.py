"""保龄球之王按本款线图、奖杯表和开发段卷轴生成新回合。"""
import json
import re
from fixed_summoning_lines import _paylines, require
from original_payout_audit import BOWLING_SYMBOLS, scalar_table
from ways_engine import require_sample

FAMILY = 'bowling-trophy-lines'
GAPS = ['卷轴、奖杯补位和免费玩法触发率取自开发段。其他注额的奖杯展示字段、厂商概率和 4000 倍封顶回包待核实。']


def matches(identity, wording):
    return identity == ('perfect-strike','v4') and all(s in wording for s in
        ('5 bet lines (fixed)', '3 or more Trophy', '10 Free Spins', 'x2, x5 or x10', '4000'))


def compile_family(steps, gameinfo, tables, wording, split, *, directory, manifest, line_sources):
    from emitter import audit_native_steps
    require(gameinfo.get('mxl')==5, '保龄球之王的原版固定线数变化')
    refs={s['sha256'] for s in line_sources if s.get('paytable')}
    payouts={}
    for a in manifest['assets']:
        if a['source_sha256'] not in refs:
            continue
        doc=json.loads((directory/a['file']).read_bytes())
        for seg in doc.get('data',[]):
            if seg.get('segment_id')!='trophy_payout':
                continue
            for sec in seg['segment_content']:
                if sec.get('id')!='trophy_payout_table':
                    continue
                for row in sec['content']:
                    icons=row['icon']['img_src']
                    icon=re.fullmatch(r'paytable_symbols s_prize-([4-9])',icons[0]) if len(icons)==1 else None
                    factor=re.fullmatch(r'PerfectStrikePayout\.([1-9][0-9]*)Bet',row['desc']['string'])
                    require(icon and factor and icon[1] not in payouts,'奖杯数量和倍率的对应关系变化')
                    payouts[icon[1]]=int(factor[1])
    require(set(payouts)==set('456789'), '未取得四至九个奖杯的原版赔率')
    train=steps[:split]
    paid=[s for s in train if s['st']==1]
    free=[s for s in train if s.get('itfs') or s['st']==21]
    require_sample(any(s['st']==4 and s['nst']==1 for s in train) and any(s['st']==21 and s['nst']==1 for s in train),
                   '请保留结清的普通奖杯重转和完整免费玩法，以及后续独立留出局。')
    display_units={round(100*s['ipp']/payouts[str(s['ipc'])],8) for s in train if s.get('ipp') and str(s.get('ipc')) in payouts}
    require_sample(len(display_units)==1 and next(iter(display_units)).is_integer(),'需要核对本款奖杯展示字段与赔率的关系。')
    model=dict(schema=1,family=FAMILY,implementation='perfect_strike',width=3,height=3,base_bet=5,
               coins=gameinfo['cs'],levels=gameinfo['ml'],flags={k:paid[0][k] for k in ('pf','wk','wt')},
               win_thresholds=[gameinfo['wt'][k] for k in ('mw','bw','mgw','smgw')],
               trophy_display_unit=int(display_units.pop()),lines=_paylines(directory,manifest,3,3,5,sources=line_sources),
               paytable=scalar_table(line_sources,BOWLING_SYMBOLS,range(3,10)),trophies=payouts,
               paid_draws=len(paid),free_triggers=sum(bool(s.get('itfs')) for s in paid),
               multiplier_reels=[s['fs']['mrl'] for s in free],
               refills=[v for s in train if s['st'] in (4,22) for reel in s['rns'] for v in reel])
    for group,source in [('paid_reels',paid),('free_reels',free)]:
        model[group]=[[s['orl'][i:i+3] for s in source] for i in (0,3,6)]
    return model,audit_native_steps(model,steps,split)
