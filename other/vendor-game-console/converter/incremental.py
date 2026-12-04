"""用当前成品补齐同版资源与规则，并让新引擎重新计算历史样本。"""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
from urllib.parse import urlsplit

import product_store as store

INDEX = 'frontend/fixtures/resource-index.json'
PARTIAL = 'frontend/资源索引.json'
REPORT = 'docs/逐局验收.json'
SAMPLES = 'backend/fixtures/normal_spins.ts'
REGRESSION = 'backend/fixtures/regression/'
HEX = re.compile('[a-f0-9]{64}')


class MergeConflict(ValueError):
    kind = 'needs_adapter'


def conflict(reason):
    raise MergeConflict('增量合并暂停，当前成品保留。' + reason)


def data(item, name):
    expected = item['files'].get(name)
    if not expected:
        conflict('旧清单没有记录 ' + name)
    raw = store.local(item['path'] / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        conflict('原文件已变化，请重新核对 ' + name)
    return raw


def doc(item, name):
    return json.loads(data(item, name))


def snapshot(root, game):
    with store.lock(root) as repo:
        if (repo/'pending.json').exists():
            conflict('上次合并尚待确认。')
        item = store.find(root, game)
        if not item:
            return None
        previous = store.describe(item['path'], True)
        include_legacy(previous,repo)
        return previous


def config(item):
    if 'instance/service.json' not in item['files']:
        return None
    code = doc(item, 'instance/service.json')['id']
    return doc(item, 'instance/config/' + code + '.json')


def assets(item):
    result = {}
    if INDEX in item['files']:
        rows = doc(item, INDEX)['resources']
    elif PARTIAL in item['files']:
        rows = [dict(r, source=r['origin']+r['path'], path=r['file'].removeprefix('frontend/'),
                     source_size=r['source_bytes']) for r in doc(item, PARTIAL)['assets']]
    else:
        return result
    for r in rows:
        url = urlsplit(r['source'])
        if (url.scheme not in ('http','https') or not url.hostname or url.username or url.password
                or url.query or url.fragment or not HEX.fullmatch(r['source_sha256'])):
            conflict('旧资源未能确认公开来源或摘要。')
        key = (url.scheme+'://'+url.netloc, url.path)
        if key in result:
            conflict('旧资源路径不唯一 ' + url.path)
        result[key] = r
    return result


def restore_asset(old, key, row, raw, source, forbidden):
    """优先使用上一版已校验的静态对象。已经改写的文档须找原件重新定位链接。"""
    from captured_client import PRIVATE_ROUTE, SENSITIVE_VALUE, write_asset, MAX_TOTAL
    from native_frontend import MIMES
    from reader import _disk_body
    if PRIVATE_ROUTE.search(key[1]) or not key[1].startswith('/'):
        conflict('无法把该路径确认成静态资源。')
    content = data(old, 'frontend/'+row['path'])
    sha = hashlib.sha256(content).hexdigest()
    if sha != row['sha256']:
        conflict('旧资源索引与文件不符 ' + key[1])
    ext = PurePosixPath(row['path']).suffix.lower()
    mime = row.get('mime') or next(iter(sorted(MIMES.get(ext, []))), None)
    if not mime or SENSITIVE_VALUE.search(content) or any(v in content for v in forbidden):
        conflict('旧资源未通过类型或公开内容核对 ' + key[1])
    if sha != row['source_sha256'] and ext != '.png':
        # 不把已经本地化的 CSS、JSON 或注入过适配脚本的 HTML 当原件再处理。
        bodies = (source if source.is_dir() else source.parent)/'bodies'
        original = row['source_sha256']
        for file in bodies.glob(original + '.*'):
            if not re.fullmatch(original+r'\.[a-z0-9]+', file.name):
                continue
            payload = _disk_body(file, row['source_size'], original)
            return write_asset(raw, key, payload, mime, forbidden, set(), MAX_TOTAL)
        conflict('旧版文档已改写，需要找回原抓取正文 ' + key[1])
    if ext == '.png' and (not content.startswith(b'\x89PNG\r\n\x1a\n') or len(content)<33 or content[28]!=1):
        conflict('旧图未通过 Adam7 核对 ' + key[1])
    name = 'client/objects/'+sha+ext
    path = raw/name
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(content)
    return dict(origin=key[0], path=key[1], file=name, mime=mime, sha256=sha, output_bytes=len(content),
                source_sha256=row['source_sha256'], source_bytes=row['source_size'],
                **({'pixels': row['pixels']} if row.get('pixels') else {}))


def combine_assets(old, raw, source, result, forbidden):
    """在读取规则、构造本地路由和浏览器验收之前合并。只消除确实有同版正文的缺件。"""
    from captured_client import MAX_FILES, MAX_TOTAL
    previous = assets(old)
    if not previous:
        conflict('旧成品没有可核验的静态资源索引。')
    file = raw/'offline-assets.json'
    manifest = store.read(file)
    current = {(r['origin'], r['path']): r for r in manifest['assets']}
    if len(current) != len(manifest['assets']):
        conflict('新批次的静态资源路径不唯一。')
    shared = current.keys() & previous.keys()
    for k in sorted(shared):
        if current[k]['source_sha256'] != previous[k]['source_sha256']:
            conflict('同路径原件内容不同，请核对版本或处理冲突后重试 '+k[1])
    missing = {k for k,r in previous.items() if not r.get('history_shared') and not r.get('shared_index_sha256')} - current.keys()
    entry = manifest.get('entry') or {}
    start = (entry.get('origin'),entry.get('path'))
    main = (start[1] or '').rsplit('/',1)[0]+'/assets/main/'
    scripts = {k for k in previous if k[1].startswith(main) and k[1].endswith('.js')}
    # 没有完整入口的人工导出只能在本次重新取得所有原件时升级，不能猜测版本。
    if INDEX in old['files'] or missing:
        if start not in shared or not scripts or not scripts.issubset(shared):
            conflict('无法同时核对旧版启动 HTML 和主脚本，请保留同版启动记录。')
    images = {}
    image_index = 'frontend/fixtures/image-conversion-report.json'
    if missing and image_index in old['files']:
        images = {r['path']:r for r in doc(old,image_index)['images']}
    for key in sorted(missing):
        r = previous[key]
        asset = restore_asset(old,key,r,raw,source,forbidden)
        if r['path'] in images:
            asset['pixels'] = {k:v for k,v in images[r['path']].items()
                               if k not in ('source_path','path','interlace_method','before_bytes','after_bytes')}
        manifest['assets'].append(asset)
    if len(manifest['assets']) > MAX_FILES or sum(r['output_bytes'] for r in manifest['assets']) > MAX_TOTAL:
        conflict('合并后的资源数量或大小超限。')
    store.write(file,manifest)
    result['resource_count'] = len(manifest['assets'])
    result['resource_issues'] = [r for r in result.get('resource_issues',[])
                                 if not (r.get('kind')=='needs_capture' and (r['origin'],r['path']) in missing)]
    return dict(parent=old['hash'], matched_assets=len(shared), restored_assets=[k[1] for k in sorted(missing)],
                added_assets=[k[1] for k in sorted(current.keys()-previous.keys())], inherited_rules=[],
                regressions=[])


def extend_map(prior, new, path, inherited):
    """只合并有明确键的规则。数组中的位置有含义，不能按集合拼接。"""
    if not isinstance(prior,dict) or not isinstance(new,dict):
        if prior != new:
            conflict('同一条规则出现两个值，请核对 '+path)
        return
    keys = {str(k):k for k in new}
    for key,value in prior.items():
        label = path+'.'+str(key)
        if str(key) not in keys:
            new[key] = value
            inherited.append(label)
        else:
            extend_map(value,new[keys[str(key)]],label,inherited)


def combine_rules(old, model, report):
    prior = config(old)
    if prior is None:
        return
    for key in ('game_id','base_bet','width','height','wild'):
        if key in prior and prior[key] != model.get(key):
            conflict('旧版与候选版的 '+key+' 不一致。')
    if (prior.get('family'),prior.get('implementation')) != (model.get('family'),model.get('implementation')):
        # 引擎升级可更换实现，须自行完整支持旧玩法，不能跨模型复制字段。
        report['engine_changed'] = True
    else:
        for key in ('paytable','aliases'):
            if isinstance(prior.get(key),dict):
                extend_map(prior[key],model.setdefault(key,{}),key,report['inherited_rules'])
        if isinstance(prior.get('lines'),list):
            lines = model.setdefault('lines',[])
            overlap = min(len(lines),len(prior['lines'])) if isinstance(lines,list) else 0
            if not isinstance(lines,list) or lines[:overlap] != prior['lines'][:overlap]:
                conflict('原有支付线编号或位置发生变化。')
            if len(lines)<len(prior['lines']):
                report['inherited_rules'].extend('lines.'+str(i+1) for i in range(len(lines),len(prior['lines'])))
                lines.extend(prior['lines'][len(lines):])
    for key in ('coins','levels'):
        if any(n not in model.get(key,[]) for n in prior.get(key,[])):
            conflict('候选版缺少已支持的投注档位 '+key)
    if prior.get('duel') and not model.get('duel'):
        conflict('旧版已经支持猜拳奖励，候选版缺少该机制。')


def sample_group(item):
    audit = doc(item,REPORT)
    if not audit.get('typescript',{}).get('passed'):
        return None
    text = data(item,SAMPLES).decode('utf8').strip()
    match = re.fullmatch(r'export\s+const\s+normalSpins\s*=\s*(\[.*\])\s*;?', text, re.S)
    if not match:
        conflict('旧版样本不是可核验的数据数组。')
    group = dict(steps=json.loads(match[1]),split=audit['training_steps'])
    fields = audit['typescript'].get('checked_fields') or []
    if (audit.get('scope')=='base_lines' and set(fields)=={'tb','wp','rwsp','lw','tw'}
            and all('_battle' not in step and 'sf' not in step for step in group['steps'])):
        group['lineOnly'] = True
    return group


def encoded(group):
    return json.dumps(group,sort_keys=True,allow_nan=False,separators=(',',':')).encode()


def group_hash(group):
    return hashlib.sha256(encoded(group)).hexdigest()


def include_legacy(old, repo):
    """首次升级时，沿已记录的合并关系找回早期已通过的测试。以后由成品自带的样本继续传递。"""
    if not old or SAMPLES not in old['files'] or 'incremental' in doc(old,REPORT):
        return
    links = {}
    for file in (repo/'merges').glob('*.json'):
        record = store.read(store.local(file))
        if record.get('parent') and record.get('result'):
            links.setdefault(record['result'],[]).append(record)
    seen = {old['hash']}
    pending = [old['hash']]
    while pending:
        for link in links.get(pending.pop(),[]):
            key = link['parent']
            if key in seen:
                continue
            seen.add(key)
            folder = store.child(repo/'versions',link['backup'])
            ancestor = store.describe(folder,True)
            if ancestor['hash']!=key or store.identity(ancestor['game'])!=store.identity(old['game']):
                conflict('历史合并记录和旧版身份不符。')
            if SAMPLES in ancestor['files']:
                old.setdefault('legacy_groups',{}).update(groups(ancestor))
            if 'incremental' not in doc(ancestor,REPORT):
                pending.append(key)


def groups(old):
    result = dict(old.get('legacy_groups',{}))
    for name in old['files']:
        if name.startswith(REGRESSION):
            group = doc(old,name)
            key = group_hash(group)
            if name != REGRESSION+key+'.json':
                conflict('历史样本摘要不符。')
            result[key] = group
    group = sample_group(old)
    if group:
        result[group_hash(group)] = group
    return result


def sample_group_from_input(current,previous):
    if previous.get('lineOnly') and all('_battle' not in s and 'sf' not in s for s in current['steps']):
        return dict(current,lineOnly=True)
    return current


def verify_previous(old, product, report, new_group):
    """用实际候选服务的引擎及配置重跑每一批历史测试，禁止把历史样本算进新留出集。"""
    for key,group in groups(old).items():
        run = subprocess.run(['node','backend/fixtures/verify-captures.mjs','--regression'],
                             input=encoded(group),capture_output=True,cwd=product,timeout=150)
        try:
            result = json.loads(run.stdout)
        except ValueError:
            conflict('候选引擎无法复算历史样本 '+key[:12]+'。请适配旧玩法或样本结构。')
        battle = (result.get('battle') or {}).get('real',{})
        count = len(group['steps'])
        if (run.returncode or not result.get('passed') or result.get('compared') != count
                or result.get('mismatches') or battle.get('differences')
                or any(s.get('_battle') for s in group['steps']) and battle.get('consistent')!=count):
            diff = (result.get('mismatches') or battle.get('differences') or [None])[0]
            conflict('旧样本 '+key[:12]+' 未通过新版复算。'+(str(diff)[:220] if diff else '请核对历史玩法和计算结果。'))
        # 相同的一整组只保留一份。跨版本保留每组原顺序及独立留出分界。
        current = sample_group_from_input(new_group,group)
        if key != group_hash(current):
            file = product/REGRESSION/(key+'.json')
            file.parent.mkdir(parents=True,exist_ok=True)
            file.write_bytes(encoded(group))
        report['regressions'].append(dict(sha256=key,steps=count,passed=True,
                                          scope='line_awards' if group.get('lineOnly') else 'captured_fields'))


def passed(item):
    audit = doc(item,REPORT)
    result = set()
    for section in ('checks','acceptance'):
        for name,status in audit.get(section,{}).items():
            if status == 'passed':
                result.add(section+'.'+name)
    if audit.get('publication_ready') is True:
        result.add('publication_ready')
    for name,status in audit.get('history',{}).get('verification',{}).items():
        if status == 'passed':
            result.add('history.'+name)
    for name,panel in audit.get('service_check',{}).get('menuAssets',{}).items():
        if isinstance(panel,dict) and panel.get('status') == 'passed':
            result.add('menu.'+name)
    verified = audit.get('typescript',{})
    if verified.get('passed'):
        result.add('typescript')
        result.update('example.'+k for k in verified.get('examples',{}))
    model = config(item) or {}
    result.update('feature.'+k for k in model.get('supported_features',[]))
    if model.get('duel'):
        result.add('feature.duel')
    protocol = 'backend/fixtures/client-protocol.ts'
    if protocol in item['files']:
        text = data(item,protocol).decode('utf8').strip()
        match = re.fullmatch(r'export\s+const\s+clientProtocol[^=]*=\s*(\{.*\})\s*;?',text,re.S)
        if not match:
            conflict('无法核对旧版和新版支持的游戏操作。')
        routes = json.loads(match[1])
        for key in ('spinPath','infoPath','selectionPath','updatePath'):
            if routes.get(key):
                result.add('route.'+key+'='+routes[key])
    return result


def guard(old, new):
    """最终合入时再核对覆盖范围，普通、正式、人工放行三条路径共用。"""
    if not old or not ({INDEX,PARTIAL,SAMPLES} & old['files'].keys()):
        return
    previous, current = assets(old), assets(new)
    for key,asset in previous.items():
        if key not in current or current[key]['source_sha256'] != asset['source_sha256']:
            conflict('候选缺失或改变了旧版原件 '+key[1])
    before, after = passed(old), passed(new)
    lost = sorted(before-after)
    if lost:
        conflict('旧版已通过的项目未保留 '+', '.join(lost[:8]))
    history = groups(old)
    if history:
        report = doc(new,REPORT).get('incremental',{})
        if report.get('parent') != old['hash']:
            conflict('候选没有基于当前成品进行历史验算。')
        verified = {r['sha256']:r['steps'] for r in report.get('regressions',[]) if r.get('passed') is True}
        kept = groups(new)
        for key,group in history.items():
            if key not in kept or verified.get(key) != len(group['steps']):
                conflict('旧版验收样本未保留或未复算 '+key[:12])
    return dict(retained_checks=sorted(before),added_checks=sorted(after-before),
                retained_assets=len(previous),added_assets=len(current.keys()-previous.keys()),
                regression_groups=len(history),regression_steps=sum(len(g['steps']) for g in history.values()))


def summary(report):
    if not report:
        return ''
    count = sum(r['steps'] for r in report['regressions'])
    return (f" 同版资源沿用 {report['matched_assets']} 项、从旧版补回 {len(report['restored_assets'])} 项、"
            f"新增 {len(report['added_assets'])} 项。补回规则 {len(report['inherited_rules'])} 项。"
            f"旧版回归通过 {count} 步，单独统计。")
