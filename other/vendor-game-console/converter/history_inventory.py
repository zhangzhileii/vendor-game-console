"""只读盘点 FP 原包与已登记成品。不访问钱包，不输出启动地址、请求正文或玩家身份。"""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'recorder'))
from fp_game_paths import archive_directories
DETAIL = {'74':'bd3ea8943a.1b72c.json','108':'6ba8186500.232cd.json'}
API = {'/web-api/game-proxy/v2/BetSummary/Get':'summary',
       '/web-api/game-proxy/v2/BetHistory/Get':'list'}
RULES = ROOT.parent/'tooling/history/assets.json'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def captured(file):
    raw = file.read_bytes()
    doc = json.loads(raw)
    target = doc.get('target_game') or {}
    gid = str(target.get('externalId',''))
    result = dict(name=file.parent.name,brand=target.get('brand'),external_id=gid,revision=sha(raw),
                  summary=0,list=0,nonempty=0,detail_files=[],invalid=0)
    for row in doc.get('rows',[]):
        path = urlsplit(row.get('url','')).path
        name = path.rsplit('/',1)[-1]
        if path not in API and name not in DETAIL.values():
            continue
        try:
            body = (file.parent/row['body']).resolve(strict=True)
            if not body.is_relative_to((file.parent/'bodies').resolve()) or row.get('status') != 200:
                raise ValueError
            data = body.read_bytes()
            if sha(data)!=row['sha256']:
                raise ValueError
            value = json.loads(data)
            if path in API:
                dt = value.get('dt')
                if value.get('err') or not isinstance(dt,dict):
                    raise ValueError
                if API[path]=='list':
                    if not isinstance(dt.get('bh'),list):
                        raise ValueError
                    result['nonempty'] += int(bool(dt['bh']))
                elif 'bs' not in dt or (dt['bs'] is not None and not isinstance(dt['bs'],dict)):
                    raise ValueError
                result[API[path]] += 1
            elif isinstance(value,(dict,list)) and value and not (isinstance(value,dict) and value.get('err')):
                result['detail_files'].append(dict(name=name,sha256=sha(data)))
            else:
                raise ValueError
        except (KeyError,TypeError,ValueError,AttributeError,OSError):
            result['invalid'] += 1
    needs=[]
    if result['brand']!='PG':
        needs.append('核实本品牌原生历史入口和协议')
    else:
        if not result['summary'] or not result['list']:
            needs.append('打开 History，切换今天、近七天和自定义日期，保留请求及响应')
        if not result['nonempty']:
            needs.append('选择已有记录的日期，打开一局并展开子局')
        if gid in DETAIL and not any(x['name']==DETAIL[gid] for x in result['detail_files']):
            needs.append('已知发行缺少 '+DETAIL[gid]+'，核对版本并补抓依赖')
        needs.append('核验原版回放、末页、空日期及跨会话查询')
    result['next']=needs
    return result


def products():
    dbfile=ROOT/'instance/worklist/worklist.sqlite'
    if not dbfile.is_file():
        return []
    db=sqlite3.connect(dbfile.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)
    try:
        rows=db.execute("SELECT id,game_id,revision,output,delivery_sha256 FROM conversion_jobs WHERE status='success' ORDER BY id").fetchall()
    finally:
        db.close()
    rules=json.loads(RULES.read_bytes())
    out=[]
    for job,game,rev,path,digest in rows:
        r=dict(job=job,game=game,revision=rev,status='待核对',missing=[],checks={})
        out.append(r)
        try:
            root=(ROOT/path).resolve(strict=True)
            if not root.is_relative_to((ROOT/'completed').resolve()):
                raise ValueError
            data=(root/'GTT交付清单.json').read_bytes()
            m=json.loads(data)
            if sha(data)!=digest or m['archive_revision']!=rev or m['capture_game_id']!=game:
                raise ValueError
            files={f['path']:f['sha256'] for f in m['files']}
            r.update(code=m['game_code'],gid=str(m['provider_game_id']),delivery=digest)
            for rule in rules:
                if all(files.get('frontend/'+p)==h and sha((root/'frontend'/p).read_bytes())==h
                       for p,h in rule['anchors'].items()):
                    r['matched']=True
                    for a in rule['assets']:
                        key='frontend/'+a['path']
                        if key not in files:
                            r['missing'].append(a['path'])
                        elif sha((root/key).read_bytes())!=files[key]:
                            raise ValueError
            key=m.get('history_profile')
            if not key:
                r['status']='旧成品，缺少 History 分项报告'
            else:
                if key!='instance/history-profile.json' or sha((root/key).read_bytes())!=files[key]:
                    raise ValueError
                profile=json.loads((root/key).read_bytes())
                r['checks']=profile['verification']
                if profile.get('game')!=r['code'] or profile.get('provider_game_id')!=r['gid'] or profile.get('archive_revision')!=rev:
                    raise ValueError
                r['gaps']=profile.get('missing',[])
                r['added']=profile.get('assets',{}).get('added',[])
                r['next']=profile.get('capture',{}).get('next',[])
                r['status']='History 有失败项' if 'failed' in r['checks'].values() else '已生成分项报告，按项核实'
            if not r.get('matched'):
                r['status']+='，共享插件版本待核对'
        except (KeyError,ValueError,TypeError,OSError):
            r['status']='身份、清单或文件校验未通过'
    return out


def scan():
    archives=[]
    for folder in sorted(archive_directories(ROOT/'game/fp')):
        file = folder/'manifest.json'
        if not file.is_file():
            continue
        try:
            archives.append(captured(file))
        except (OSError,ValueError,TypeError,AttributeError):
            archives.append(dict(name=file.parent.name,invalid=1,next=['归档读取失败，检查保存状态']))
    return dict(archives=archives,products=products())


if __name__=='__main__':
    print(json.dumps(scan(),ensure_ascii=True))
