"""仅跟踪有同款原包证明的已付费奖励，不参与下注次数和转换验收。"""
import hashlib
import json
import math
import re
from dataclasses import dataclass
from urllib.parse import urlsplit


BONUS_ROUTES = {
    '/game-api/hood-vs-wolf/v2': (32, '/Gesture/Select'),
    '/game-api/tree-of-fortune/v2': (3, '/Spin/Bonus'),
    '/game-api/dragon-legend/v2': (3, '/spin'),
    '/game-api/mr-hallow-win/v2': (3, '/Spin'),
    '/game-api/galactic-gems/v2': (22, '/Spin'),
}
GAME_ROUTES = {'tes-18':'/game-api/hood-vs-wolf/v2','tes-26':'/game-api/tree-of-fortune/v2',
               'tes-29':'/game-api/dragon-legend/v2','tes-35':'/game-api/mr-hallow-win/v2',
               'tes-86':'/game-api/galactic-gems/v2'}


def bonus_route(url):
    parsed = urlsplit(url)
    for base, (_, suffix) in BONUS_ROUTES.items():
        if parsed.scheme in ('https', 'http') and parsed.path.lower() == (base + suffix).lower():
            return parsed.scheme, parsed.netloc.lower(), base
    return None


@dataclass(frozen=True)
class BonusStep:
    route: tuple
    parent: str
    sid: str
    balance: float
    body: str
    next_state: int = 0

    def stamp(self):
        return hashlib.sha256(f'{self.route[2]}:{self.parent}:{self.sid}'.encode()).hexdigest()


def advance(previous, si, route, digest, *, restored=False):
    if not route or route[2] not in BONUS_ROUTES or not digest:
        return previous
    side_state = BONUS_ROUTES[route[2]][0]
    parent, sid = map(str, (si.get('psid'), si.get('sid')))
    st, nst = si.get('st'), si.get('nst')
    if (not all(re.fullmatch(r'[1-9][0-9]{0,23}', s) for s in (parent, sid)) or
            type(st) is not int or type(nst) is not int or
            not all(type(si.get(k)) in (int, float) and math.isfinite(si[k]) and si[k]>=0
                    for k in ('tb', 'tw', 'blb', 'blab', 'bl'))):
        return previous
    if (abs(si['blb']-si['tb']-si['blab'])>1e-5 or abs(si['blab']+si['tw']-si['bl'])>1e-5):
        return previous
    if route[2] == GAME_ROUTES['tes-86']:
        # 原窗付费入场 1→4，清除最后障碍进入 21，再由同父局零投注续至 22。
        # 只跟踪已付费原局，超时恢复交给原页面；这里不产生游戏请求。
        if previous:
            if (previous.route != route or previous.parent != parent or int(sid) <= int(previous.sid)
                    or st != previous.next_state or si['tb'] != 0 or abs(previous.balance - si['blb']) > 1e-5):
                return previous
            if nst == 1:
                return None
        elif not (st == 1 and nst == 4 and parent == sid and si['tb'] > 0
                  or restored and st in (4, 21, 22) and si['tb'] == 0 and int(sid) > int(parent)):
            return None
        if (st, nst) not in ((1,4), (4,4), (4,21), (21,22), (22,22)) or not isinstance(si.get('bns'), dict):
            return previous
        return BonusStep(route, parent, sid, si['bl'], digest, nst)
    if previous:
        if (previous.route!=route or previous.parent!=parent or int(sid)<=int(previous.sid) or
                si['tb']!=0 or st!=side_state or abs(previous.balance-si['blb'])>1e-5):
            return previous
        # 只在同父局确实回到普通状态时交还驱动；未知后继不能当作已结算。
        if nst!=side_state:
            return None if nst==1 else previous
    elif not (nst==side_state and (st==1 and sid==parent and si['tb']>0 or
                                   restored and st==side_state and si['tb']==0 and int(sid)>int(parent))):
        return None
    if not isinstance(si.get('bns'), dict):
        return previous
    return BonusStep(route, parent, sid, si['bl'], digest)


class RewardActivity:
    """随录制窗口快照发布的奖励活动序号，独立于普通 Spin 行。"""
    def __init__(self, game):
        self.path=GAME_ROUTES[game]
        self.entry=0
        self.step=None
        self.sent=''
        self.revision=0
        self.last_stamp=None

    def request(self, row, entry):
        if entry!=self.entry:
            self.entry=entry
            self.step=None
        if (self.step and row['method']=='POST' and bonus_route(row['url'])==self.step.route and
                self.sent!=self.step.sid):
            self.sent=self.step.sid
            self.revision+=1

    def response(self, row, raw):
        if (row['method']!='POST' or row['status']!=200 or row.get('fp_rule_entry_row')!=self.entry or
                not raw or len(raw)>16384):
            return
        url=urlsplit(row['url'])
        path=url.path.lower()
        if path not in (self.path+'/spin', self.path+'/gameinfo/get', (self.path+BONUS_ROUTES[self.path][1]).lower()):
            return
        info=path.endswith('/gameinfo/get')
        try:
            data=json.loads(raw)
            if data['err'] is not None:return
            dt=data['dt']
            si=dt['ls']['si'] if info else dt['si']
            if not isinstance(si,dict) or info and dt.get('bl')!=si.get('bl'):return
        except (KeyError,TypeError,ValueError):
            return
        route=(url.scheme,url.netloc.lower(),self.path)
        next_step=advance(self.step,si,route,hashlib.sha256(raw).hexdigest(),restored=info)
        if next_step==self.step:return
        self.step=next_step
        stamp=next_step.stamp() if next_step else None
        if self.last_stamp!=stamp:
            self.last_stamp=stamp
            self.revision+=1
