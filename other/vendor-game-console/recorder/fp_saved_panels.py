"""从本游戏已保存的同版启动中复用静态帮助资料，保留实际采集出处。"""
from collections import defaultdict
from datetime import datetime
from io import BytesIO
import json
import re
from urllib.parse import parse_qs, urlsplit

from compile_engine import read_rules
from fp_game_paths import checked_directory, directory_for
from fp_sources import same_version, static_key, external_tag_manager
from reader import _body_path, _disk_body


def locale(url):
    query=parse_qs(urlsplit(url).query)
    return tuple((key,tuple(query[key])) for key in ('l','lang','language','locale') if key in query)


def version(rows,entry):
    paths=defaultdict(set)
    for row in rows:
        key=static_key(row)
        if key and row.get('status')==200 and row.get('size') and not external_tag_manager(key,entry):
            paths[key].add(row['sha'])
    return paths


def saved_loads(folder,target):
    manifest=json.loads((folder/'manifest.json').read_bytes())
    if any(manifest['target_game'].get(k)!=target.get(k) for k in ('site','brand','externalId')):
        return []
    sessions=manifest['fp_archive']['sessions']
    groups=defaultdict(list)
    for row in manifest['rows']:
        if row.get('method')=='GET' and row.get('fp_rule_entry_row') and row.get('sha256'):
            groups[row['fp_batch_id'],row['fp_rule_entry_row']].append(dict(row,sha=row['sha256'],id=row['fp_row_id']))
    loads=[]
    for (sid,number),rows in groups.items():
        session=sessions[sid]
        entry=next((r for r in rows if r['id']==number and r.get('type')=='document'),None)
        if not entry or session['state']!='completed':
            continue
        events=session.get('prior_panel_evidence',[])+session.get('panel_evidence',[])
        following=[r['started'] for (batch,n),part in groups.items() if batch==sid and n>number for r in part if r['id']==n]
        end=min(following,default=None)
        def belongs(e):
            if e.get('entry_row') is not None:
                return e['entry_row']==number
            # 旧记录未写入口序号，按该批真实的两次导航时间划分。
            try:
                t=datetime.fromisoformat(e['observed_at'])
                return datetime.fromisoformat(entry['started'])<=t and (not end or t<datetime.fromisoformat(end))
            except (ValueError,KeyError,TypeError):
                return False
        panels={e['kind']:e for e in events if isinstance(e,dict) and e.get('kind') in ('rules','paytable') and
                re.fullmatch(r'[0-9a-f]{64}',str(e.get('content_sha256'))) and not e.get('source_batch') and e.get('batch_id')==sid and
                e.get('window_id')==session['fp_window_id'] and e.get('game_id')==target['site'] and belongs(e)}
        report=session.get('protocol_evidence') or {}
        loads.append((folder,entry,rows,panels,report if report.get('entry_row')==number else {}))
    return loads


class SavedPanels:
    def __init__(self,root,target):
        self.root,self.target=root,target
        self.stamp=None
        self.saved=[]
        self.previous=[]
        self.materials={}
        self.line_materials={}
        self.expected={}

    def saved_line_assets(self,folder,items,root,prior,requested,current):
        from PIL import Image
        styles,pictures=[],[]
        for row in items:
            key=static_key(row)
            if not key or key[1].rsplit('/',1)[0]+'/'!=root or row['status']!=200 or not 0<row['size']<4_000_000:
                continue
            suffix=key[1].rsplit('.',1)[-1].lower()
            if suffix not in ('css','png','jpg','jpeg','webp') or len(prior[key])!=1 or key in requested and current.get(key)!={row['sha']}:
                continue
            try:
                path=_body_path(folder,row['body'])
                if not checked_directory(folder,path.parent) or path.is_symlink():
                    continue
                stamp=(path,row['sha'],path.stat().st_mtime_ns,suffix)
                if stamp not in self.line_materials:
                    body=_disk_body(path,row['size'],row['sha'])
                    if suffix=='css':
                        css=body.decode('utf8')
                        size=re.search(r'background-size:(\d+)px (\d+)px',css)
                        size=tuple(map(int,size.groups())) if size and re.search(r'\.(?:iw_)?paytable_paylines?\.(?:pl|paytable_|pay_line_|payline_)0*1\{',css) else None
                    else:
                        with Image.open(BytesIO(body)) as img:
                            size=img.size
                    self.line_materials[stamp]=size
                size=self.line_materials[stamp]
            except (OSError,ValueError,KeyError,TypeError,Image.DecompressionBombError):
                continue
            if size:
                asset=dict(origin=key[0],path=key[1],file=str(path),output_bytes=row['size'],source_sha256=row['sha'])
                (styles if suffix=='css' else pictures).append((size,asset))
        sizes={size for size,_ in styles}
        # 不同版本的路径和摘要仍由调用者拒绝。候选图集将由逐线像素核验唯一确定。
        return [a for size,a in [*styles,*pictures] if size in sizes]

    def sources(self):
        if self.root is not None:
            folder=directory_for(self.root,self.target)
            if (folder/'manifest.json').exists():
                stat=(folder/'manifest.json').stat()
                stamp=(folder,stat.st_mtime_ns,stat.st_size)
                if stamp!=self.stamp:
                    self.saved=saved_loads(folder,self.target)
                    self.stamp=stamp
            else:
                self.saved,self.stamp=[],None
        return [*self.saved,*self.previous]

    def control_script(self, entry, rows):
        """暖启动可能沿用游戏内缓存。只取来源、入口及共同资源均匹配的唯一主脚本。"""
        key=static_key(entry)
        main=re.compile(re.escape(key[1].rsplit('/',1)[0])+r'/assets/main/index(?:[.-][\w-]+)?\.js$')
        current=version(rows,key)
        candidates={}
        for folder,old,items,_,_ in self.sources():
            if static_key(old)!=key or old['sha']!=entry['sha'] or locale(old['url'])!=locale(entry['url']):
                continue
            prior=version(items,key)
            if not same_version((key,entry['sha']),current,(key,old['sha']),prior):
                continue
            for row in items:
                k=static_key(row)
                if not k or not main.fullmatch(k[1]) or row['status']!=200 or not row['size']:
                    continue
                path=_body_path(folder,row['body'])
                if not checked_directory(folder,path.parent) or path.is_symlink():
                    return None
                candidates[k,row['sha']]=(folder,dict(origin=k[0],path=k[1],file=row['body'],source_sha256=row['sha'],output_bytes=row['size']))
        if len(candidates)==1:
            return next(iter(candidates.values()))

    def resolve(self,entry,rows,manifest,current_folder,*,verified_main=None):
        key=static_key(entry)
        root=key[1].rsplit('/',1)[0]+'/'
        main=re.compile(re.escape(root)+r'assets/main/index(?:[.-][\w-]+)?\.js$')
        current=version(rows,key)
        requested={static_key(r) for r in rows if r.get('method')=='GET'}
        mains={k for k in current if main.fullmatch(k[1])}
        reused_main=None
        if not mains and not verified_main and not any(k and main.fullmatch(k[1]) for k in requested):
            # 暖启动有时只请求共享加载器。本款主脚本必须能从同版原件中唯一定位并核对正文。
            archived = self.control_script(entry, rows)
            if archived:
                folder, script = archived
                path = _body_path(folder, script['file'])
                try:
                    _disk_body(path, script['output_bytes'], script['source_sha256'])
                except (OSError, ValueError):
                    pass
                else:
                    verified_main = script
                    # 同版主脚本已核对正文。让规则验算也能核对它的版本，避免暖启动只带回菜单。
                    reused_main = dict(script,file=str(path.resolve()))
        if not mains and verified_main and main.fullmatch(verified_main['path']):
            mains={(verified_main['origin'],verified_main['path'])}
        if not mains:
            self.expected={}
            return [],{},None
        proposals=defaultdict(list)
        charts={}
        expected=defaultdict(set)
        sample=None
        for navigation,(folder,old,items,panels,report) in enumerate(self.sources()):
            if static_key(old)!=key or old['sha']!=entry['sha'] or locale(old['url'])!=locale(entry['url']):
                continue
            prior=version(items,key)
            if mains!={k for k in prior if main.fullmatch(k[1])} or not same_version((key,entry['sha']),current,(key,old['sha']),prior):
                continue
            if verified_main and prior.get((verified_main['origin'],verified_main['path']))!={verified_main['source_sha256']}:
                continue
            for asset_key,hashes in prior.items():
                expected[asset_key].update(hashes)
            if 'paytable' in panels:
                charts[navigation]=self.saved_line_assets(folder,items,root,prior,requested,current)
            checks=report.get('checks',{})
            if all(checks.get(k) for k in ('gameInfo','paidRounds','winning','losing','wallet')) and not report.get('blocked'):
                if not sample or report['paid_rounds']>sample['rounds']:
                    sample=dict(rounds=report['paid_rounds'],steps=report['observed_steps'],batch=report['batch_id'],
                                paid=report.get('holdout_paid_steps'),zero=report.get('holdout_zero_steps'))
            for row in items:
                k=static_key(row)
                if not k or not k[1].startswith(root) or not k[1].endswith('.json') or not 0<row['size']<512000 or row['status']!=200:
                    continue
                if len(prior[k])!=1 or k in requested and current.get(k)!={row['sha']}:
                    continue
                try:
                    path=_body_path(folder,row['body'])
                    if not checked_directory(folder,path.parent) or path.is_symlink():
                        continue
                    cache_key=(path,k,row['sha'],path.stat().st_mtime_ns)
                    if cache_key not in self.materials:
                        _disk_body(path,row['size'],row['sha'])
                        asset=dict(origin=k[0],path=k[1],file=str(path),output_bytes=row['size'],source_sha256=row['sha'])
                        refs=read_rules(folder,dict(entry=manifest['entry'],assets=[asset]))[2]
                        self.materials[cache_key]=(asset,refs[0] if refs else {})
                except (OSError,ValueError,KeyError,TypeError):
                    continue
                asset,ref=self.materials[cache_key]
                # 原件可能随入口预载；正文是否实际打开由单独的面板事件证明。
                for kind in ('rules','paytable'):
                    if ref.get(kind):
                        proposals[kind].append((navigation,panels.get(kind),asset,old['id']))
        assets,events={},{}
        if reused_main and not any(main.fullmatch(a['path']) for a in manifest['assets']):
            assets[reused_main['origin'],reused_main['path']]=reused_main
        local=read_rules(current_folder,manifest)[2] if proposals else []
        for kind,options in proposals.items():
            # 有些规则页同时引用通用文案和玩法正文。完整文件集合必须在一次已打开面板的导航中出现。
            by_navigation=defaultdict(dict)
            for navigation,event,asset,number in options:
                identity=(asset['origin'],asset['path'],asset['source_sha256'])
                by_navigation[navigation][identity]=asset
            identities=set().union(*by_navigation.values())
            complete=[(nav,event,number) for nav,event,_,number in reversed(options)
                      if by_navigation[nav].keys()==identities]
            selected=next((item for item in complete if item[1]),complete[0] if complete else None)
            if not selected or any(expected[origin,path]!={sha} for origin,path,sha in identities):
                continue
            if kind=='paytable' and len(identities)!=1:
                continue
            navigation,event,number=selected
            files=by_navigation[navigation]
            verified_paths={(path,sha) for _,path,sha in files}
            if any(r.get(kind) and (r['path'],r['sha256']) not in verified_paths for r in local):
                continue
            if event:
                events[kind]=dict(source_batch=event['batch_id'],source_window=event['window_id'],
                              source_entry=number,content_sha256=event['content_sha256'],
                              observed_at=event['observed_at'],kind=kind)
            for (origin,path,_),asset in files.items():
                if not any(a['origin']==origin and a['path']==path for a in manifest['assets']):
                    assets[origin,path]=asset
            if kind=='paytable':
                for nav,_,_ in complete:
                    for chart in charts.get(nav,[]):
                        k=chart['origin'],chart['path']
                        if expected[k]=={chart['source_sha256']} and k not in current:
                            assets[k]=chart
        self.expected=dict(expected)
        return list(assets.values()),events,sample
