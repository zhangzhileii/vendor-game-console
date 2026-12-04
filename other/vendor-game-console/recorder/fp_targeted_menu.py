"""只对指定原票的续抓窗核实同版菜单原件；不主动请求厂商资源。"""
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from fp_live_revision import MARKER


def read_plans(path, game):
    try:
        data=json.loads(path.read_bytes())
    except FileNotFoundError:
        return []
    plans=data if isinstance(data,list) else [data]
    return [p for p in plans if isinstance(p,dict) and p.get('game')==game]


def owner(directory, game, window, family, source):
    if not (directory/'worklist.sqlite').is_file():
        return False
    with closing(sqlite3.connect((directory/'worklist.sqlite').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        return bool(db.execute("""WITH RECURSIVE lineage(window_id,source_id) AS (
            SELECT t.window_id,t.source_id FROM queue_slots t JOIN queue_items q USING(batch_id)
            WHERE t.window_id=:window AND q.game_id=:game AND coalesce(q.family,q.batch_id)=:family
            UNION SELECT p.window_id,p.source_id FROM lineage l JOIN queue_slots p ON p.window_id=l.source_id
            JOIN queue_items q USING(batch_id) WHERE q.game_id=:game AND coalesce(q.family,q.batch_id)=:family)
            SELECT 1 FROM lineage WHERE window_id=:source AND window_id!=:window LIMIT 1""",
            dict(window=window,game=game,family=family,source=source)).fetchone())


def apply_plan(report, rows, folder, directory=MARKER.parent):
    game=report['game_id']
    if not report.get('entry_sha256') or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]*',game):
        return
    # 同一文件可分别指定多个原队列族。只有真实承接指定源窗的后继才使用该计划。
    # 两处都登记了同一原族时优先采用按游戏保存的同版计划，旧单文件可继续服务其他原窗。
    matches=[]
    for path in (directory/'定向菜单补录'/(game+'.json'),directory/'定向菜单补录.json'):
        for candidate in read_plans(path,game):
            if owner(directory,game,report['window_id'],candidate['family'],candidate['source_window']):
                matches.append(candidate)
    if not matches:
        return
    plan=next((p for p in matches if p['entry_sha256']==report['entry_sha256']),matches[0])
    target=urlsplit(plan['url'])
    status={'path':target.path,'matched_version':report['entry_sha256']==plan['entry_sha256'],'resource':None}
    report['targeted_menu']=status
    report['reused_panels']={}
    if not status['matched_version']:
        reason='原队列定向菜单补录遇到不同版本的入口，需重新核对该版本的缺件。'
        report['rule_readiness']={**report['rule_readiness'],'status':'needs_adapter','action':'review',
                                  'reason':reason,'gaps':[reason],'panels':[]}
        return
    for row in reversed(rows):
        u=urlsplit(row['url'])
        if ((u.scheme,u.netloc,u.path)!=(target.scheme,target.netloc,target.path) or row['method']!='GET'
                or row['status']!=200 or not row.get('body') or row['id']<report['entry_row']):
            continue
        body=(folder / row['body']).resolve()
        if not body.is_relative_to((folder/'bodies').resolve()):
            continue
        try:
            raw=body.read_bytes()
            valid=json.loads(raw)
        except (OSError, UnicodeError, ValueError):
            continue
        digest=hashlib.sha256(raw).hexdigest()
        if isinstance(valid,dict) and (valid.get('error') or valid.get('errors') or valid.get('err') or valid.get('success') is False):
            continue
        if valid and isinstance(valid,(dict,list)) and len(raw)==row.get('size') and digest==row.get('sha'):
            status['resource']={'row':row['id'],'sha256':digest,'bytes':len(raw)}
            break
    if status['resource'] or report.get('round_open') is True:
        return
    rule=report['rule_readiness']
    if rule.get('action') in ('open_panels','collect_samples','ready') and report.get('checks',{}).get('gameInfo'):
        reason='本次导航须实际打开规则页和赔付表，尚缺本款菜单正文 '+target.path
        report['rule_readiness']={**rule,'status':'needs_capture','action':'open_panels','panels':['rules','paytable'],
                                  'reason':reason,'gaps':[reason,*rule.get('gaps',[])]}


def apply_visible_visits(protocol, visits):
    target=protocol.get('targeted_menu')
    if not target or not target['matched_version']:
        return protocol
    current={k:v for k,v in visits.items() if v['entry']==protocol['entry_row']}
    result={**protocol,'targeted_menu':{**target,'visible_visits':current}}
    needed=[k for k in ('rules','paytable') if k not in current]
    rule=protocol.get('rule_readiness') or {}
    if (needed and rule.get('action') in ('ready','collect_samples','open_panels')
            and protocol.get('checks',{}).get('gameInfo') and protocol.get('round_open') is not True):
        reason='定向补录须从本窗菜单打开正文并逐屏查看：'+'、'.join(needed)
        result['rule_readiness']={**rule,'status':'needs_capture','action':'open_panels','panels':needed,
                                  'reason':reason,'gaps':[reason,*rule.get('gaps',[])]}
    return result


SCROLL_PANEL="""async (panels,kind)=>{
    const panel=panels[kind], root=panel?.element;
    if(!panel?.ready || !panel.evidenceText || !root || !root.isConnected ||
        root===document.scrollingElement || !root.getClientRects().length) return null;
    const wait=()=>new Promise(resolve=>setTimeout(resolve,180));
    const visible=()=>root.isConnected && root.getClientRects().length && !root.closest('[hidden],[aria-hidden=true]');
    const scrolls=[root,...root.querySelectorAll('*')].filter(el=>el.clientHeight>30 &&
        el.scrollHeight>el.clientHeight+2 && /^(auto|scroll|overlay)$/.test(getComputedStyle(el).overflowY));
    let pages=1;
    for(const el of scrolls){
        const start=el.scrollTop;
        try {
            el.scrollTop=0;
            await wait();
            while(el.scrollHeight-el.clientHeight-el.scrollTop>2){
                if(!visible() || !root.contains(el) || pages>=64) return null;
                const before=el.scrollTop;
                el.scrollTop+=Math.max(30,Math.floor(el.clientHeight*.8));
                await wait();
                if(el.scrollTop<=before+1) return null;
                pages++;
            }
        } finally { if(visible()) el.scrollTop=start; }
    }
    return visible()?{pages,scroll_areas:scrolls.length}:null;
}"""
