"""少林足球选人和赏金女王选奖励均属于原付费局。保留实际地址，仅在核对回合时归到本款。"""
import re

SPIN = '/game-api/shaolin-soccer/v4/Spin'
SELECTION = SPIN + '/Free/PlayerSelection'


QUEEN_SPIN = '/game-api/queen-of-bounty/v2/spin'
QUEEN_PICK = '/game-api/queen-of-bounty/v2/Spin/Bonus'
CHOICES = (SELECTION, QUEEN_PICK)


def check_monkey_cascade(previous, current):
    """普通及免费连消分别从 1 开始。免费次数推进后重新计数。"""
    if "cascade_index" not in current:
        return
    state = current["st"]
    if (state not in (4,22) or not previous or previous["nst"] != state
            or current["psid"] != previous["psid"]):
        raise ValueError("美猴王连消缺少同一母局的前一步")
    expected = previous["cascade_index"] + 1 if previous["st"] == state else 1
    if current["cascade_index"] != expected:
        raise ValueError("美猴王连消序号不连续")


def capture_path(path):
    # 只在离线归组时合并。保留实际动作供校验，录制器仍区分普通旋转和选择。
    return QUEEN_SPIN if path == QUEEN_PICK else round_path(path)


def round_path(path):
    return SPIN if path == SELECTION else path


def check_selection(si):
    declared = getattr(si, 'numeric_fields', ())
    free = si.get('fs') if isinstance(si, dict) else None
    symbol = si.get('ss') if isinstance(si, dict) else None
    if not (
        {'ss','ias','fs','s','ts'}.issubset(declared)
        and si.get('st') == 31 and si.get('nst') == 32
        and all(re.fullmatch(r'[1-9]\d{0,23}', str(si.get(k,''))) for k in ('sid','psid'))
        and si['sid'] != si['psid']
        and all(si.get(k) == 0 for k in ('tb','tbb','tw','np'))
        and all(type(si.get(k)) in (int,float) for k in ('blb','blab','bl'))
        and si['blb'] == si['blab'] == si['bl'] and si.get('fstc') == {'31':1}
        and len(si.get('rl',())) == 20 and type(symbol) is int and 2 <= symbol <= 6
        and (si.get('ias') is None or type(si['ias']) is bool) and isinstance(free,dict)
        and set(free) <= {'s','ts','as','aw'} and free.get('s') == free.get('ts') == 2*symbol
        and free.get('as',0)==0 and free.get('aw',0)==0
    ):
        raise ValueError('少林足球选人的父局编号、零扣注、免费次数或钱包与本款声明不符')


def check_round_action(path, si):
    if path in (QUEEN_PICK, QUEEN_SPIN):
        if not isinstance(si,dict) or (path==QUEEN_PICK)!=(si.get('st')==3):
            raise ValueError('赏金女王选择动作与原回包状态不符')
        if path==QUEEN_PICK and (si.get('nst')!=21 or si.get('tb')!=0 or si.get('tw')!=0):
            raise ValueError('赏金女王选择步骤不应再次扣注或派奖')
    if path == SELECTION:
        check_selection(si)
    elif path == SPIN and si.get('st') == 31:
        raise ValueError('少林足球选人步骤的原始接口不匹配')

def check_free_transition(previous, current):
    """核对同一选人局的实际连续记录。不能以相同状态号代替递减且结清的免费次数。"""
    if current.get('st') not in (31,32):
        return
    st = current['st']
    if not (previous and previous.get('nst') == st and previous.get('psid') == current.get('psid')
            and current.get('sid') != previous.get('sid') and current.get('sid') != current.get('psid')
            and previous.get('cs') == current.get('cs') and previous.get('ml') == current.get('ml')
            and previous.get('bl') == current.get('blb') == current.get('blab')
            and current.get('tb') == current.get('tbb') == 0):
        raise ValueError('少林足球选人或免费回合缺少同父局的上一步、相同档位或连续钱包')
    if st == 31:
        check_selection(current)
        if previous.get('st') != 1 or previous.get('sid') != current['psid'] or previous['aw'] != current['aw']:
            raise ValueError('少林足球选人未承接本次付费局')
        return
    prev_fs = previous.get('fs') or {}
    free = current.get('fs') or {}
    total = prev_fs.get('ts')
    left = free.get('s',0)
    win = current.get('tw')
    if not (previous.get('st') in (31,32) and type(total) is int and type(prev_fs.get('s')) is int
            and current.get('ss') == previous.get('ss') and current.get('ias') == previous.get('ias')
            and free.get('ts') == total and type(left) is int and 0 <= left == prev_fs['s']-1
            and free.get('as',0)==0 and current.get('fstc')=={'31':1,'32':total-left}
            and current['nst']==(32 if left else 1) and type(win) in (int,float) and win>=0
            and abs(previous['aw']+win-current['aw'])<=1e-5
            and abs(prev_fs.get('aw',0)+win-free.get('aw',0))<=1e-5
            and abs(current['blab']+win-current['bl'])<=1e-5):
        raise ValueError('少林足球免费步的剩余次数、选角、奖金累计或钱包衔接不符')
