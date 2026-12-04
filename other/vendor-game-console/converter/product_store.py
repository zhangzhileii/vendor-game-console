"""按游戏身份合入整版成品。候选、合并日志和历史都在 completed 外。"""
from contextlib import contextmanager
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import stat
import sys
from uuid import uuid4

NAMES = ('人工放行清单.json','普通局清单.json','GTT交付清单.json')
KINDS = ('local-manual-export','local-base-lines','gtt-game-source')


def safe_name(value):
    text = re.sub(r'[\x00-\x1f<>:"/\\|?*]', '_', value).strip(' .')[:85].rstrip(' .')
    if not text:
        raise ValueError('缺少有效的游戏目录名称')
    return text


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def write(path, data):
    tmp=path.with_suffix('.'+uuid4().hex)
    with tmp.open('x',encoding='utf8') as out:
        json.dump(data,out,ensure_ascii=False,indent=2)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp,path)


def read(path):
    return json.loads(path.read_bytes())


def local(path):
    if (not path.is_absolute() or path.resolve()!=path or path.is_symlink() or
            (path.exists() and getattr(path.lstat(),'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT)):
        raise ValueError('成品或历史路径包含链接或越界 '+str(path))
    return path


def directory(path):
    local(path).mkdir(parents=True,exist_ok=True)
    return local(path)


def child(parent,name):
    if not isinstance(name,str) or not name or name in ('.','..') or re.search(r'[/\\:\x00]',name):
        raise ValueError('无效的成品目录名')
    return local(parent/name)


def history(root):
    return local(root.parent/'instance'/'conversion-history'/root.name)


def identity(game):
    return (str(game['brand']).upper(),str(game['externalId']),str(game['id']))


def canonical(root,game):
    return child(local(root/'FP'),safe_name(f"{game['brand']}-{game['externalId']}-{game['name']}"))


def remove_identical(candidate,item):
    # 只回收本次候选中逐文件核验过的文件。未知文件保留，禁止递归删除。
    for key in item['files']:
        local(candidate/key).unlink()
    local(candidate/NAMES[item['rank']]).unlink()
    for folder in sorted(candidate.rglob('*'),reverse=True):
        if local(folder).is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    if not any(candidate.iterdir()):
        candidate.rmdir()


def describe(folder, verify=False):
    local(folder)
    manifests=[local(folder/name) for name in NAMES if (folder/name).exists()]
    if len(manifests)!=1:
        raise ValueError('成品必须只有一份有效清单 '+folder.name)
    manifest=manifests[0]
    m=read(manifest)
    rank=NAMES.index(manifest.name)
    if m.get('kind')!=KINDS[rank]:
        raise ValueError('清单类型与文件名不一致')
    if rank==2:
        game=dict(brand=m['brand'],externalId=m['external_id'],id=m['capture_game_id'],name=m['name_zh'])
        if str(m.get('source_site','')).lower()!='fp':
            raise ValueError('成品来源不匹配')
    else:
        game=m['game']
        if m.get('publication_ready') is not False:
            raise ValueError('本地试验产物不能声明可发布')
    files={}
    if verify:
        if not m.get('files'):
            raise ValueError('清单没有可核验文件')
        if rank==2:
            raw=json.dumps(m['files'],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
            if hashlib.sha256(raw).hexdigest()!=m['source_sha256']:
                raise ValueError('交付清单汇总摘要不匹配')
        for entry in m['files']:
            k=entry['path']
            file=folder/k
            if (not file.is_relative_to(folder) or file.relative_to(folder).as_posix()!=k or ':' in k or k in files
                    or not local(file).is_file() or file.stat().st_size!=entry['bytes'] or digest(file)!=entry['sha256']):
                raise ValueError('发现本地改动或文件缺失，未合并 '+k)
            files[k]=entry['sha256']
        declared=set(files)|{manifest.name}
        for file in folder.rglob('*'):
            key=local(file).relative_to(folder).as_posix()
            if file.is_file() and key not in declared and not key.startswith(('instance/data/','instance/logs/')):
                raise ValueError('清单外存在本地文件，请先核对再合并 '+key)
        if 'docs/逐局验收.json' not in files or 'docs/转换结果.json' not in files:
            raise ValueError('缺少可追溯的验收记录')
        result=read(folder/'docs/转换结果.json')
        if identity(result['game'])!=identity(game) or result.get('source_site')!='fp':
            raise ValueError('转换报告与清单身份不一致')
        if rank==2 and result.get('archiveRevision')!=m.get('archive_revision'):
            raise ValueError('转换报告与清单修订不一致')
    return dict(hash=digest(manifest),game=game,rank=rank,files=files,
                code=m.get('game_code'),components=m.get('components',{}),path=folder)


def find(root,game):
    site=directory(root/'FP')
    key=identity(game)
    prefix=(key[0]+'-'+key[1]+'-').casefold()
    matches=[]
    for path in site.iterdir():
        if not path.name.casefold().startswith(prefix):
            continue
        item=describe(path)
        if identity(item['game'])!=key:
            raise ValueError('同编号目录的游戏身份冲突 '+path.name)
        matches.append(item)
    if len(matches)>1:
        raise ValueError('存在多个旧目录，请按任务清单核对归档后再合并')
    return matches[0] if matches else None


@contextmanager
def lock(root):
    # 系统文件锁在进程退出时自动释放。只覆盖合入阶段，不锁抓取和验算。
    repo=directory(history(root))
    with local(repo/'merge.lock').open('a+b') as f:
        if f.tell()==0:
            f.write(b'0')
            f.flush()
        f.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(f.fileno(),msvcrt.LK_LOCK,1)
        else:
            import fcntl
            fcntl.flock(f.fileno(),fcntl.LOCK_EX)
        yield repo


def version_path(repo,sha):
    if not re.fullmatch('[a-f0-9]{64}',sha):
        raise ValueError('版本摘要无效')
    return child(directory(repo/'versions'),sha)


def undo(root,repo,op):
    dest=child(root/'FP',op['name'])
    candidate=child(repo/'candidates',op['candidate'])/'product'
    old=child(root/'FP',op['previous']) if op['previous'] else None
    if dest.exists() and describe(dest)['hash']==op['result'] and not candidate.exists():
        dest.rename(local(candidate))
    if old and not old.exists():
        previous=child(repo/'versions',op['backup'])
        if describe(previous)['hash']!=op['parent']:
            raise ValueError('历史目录摘要不一致，请保留现场核对')
        previous.rename(old)
    if old and describe(old)['hash']!=op['parent']:
        raise ValueError('当前目录已变化，不能自动回退')
    (repo/'pending.json').unlink(missing_ok=True)


def recover(root,committed=None):
    with lock(root) as repo:
        journal=repo/'pending.json'
        if not journal.exists():
            return
        op=read(local(journal))
        if op['job'] and committed is None:
            raise ValueError('工作台上次合并尚未确认，请先恢复转换队列')
        if op['job'] and committed.get(str(op['job']))==op['result']:
            finish(root,repo,op)
        else:
            undo(root,repo,op)


def finish(root,repo,op):
    live=child(root/'FP',op['name'])
    if describe(live)['hash']!=op['result']:
        raise ValueError('合入后的成品摘要不符')
    write(directory(repo/'merges')/(op['candidate']+'.json'),op)
    (repo/'pending.json').unlink()


def begin(root,game):
    with lock(root) as repo:
        if (repo/'pending.json').exists():
            raise ValueError('上一份合并仍在确认，请稍后重试')
        current=find(root,game)
        return current['hash'] if current else None


def stage(product,root,game,base,revision):
    branch=directory(directory(history(root)/'candidates')/uuid4().hex)
    write(branch/'branch.json',dict(game=game,base=base,revision=revision))
    local(product).rename(branch/'product')
    return branch/'product'


def merge(root,candidate,expected=None,job=None,game_id=None,revision=None):
    with lock(root) as repo:
        journal=repo/'pending.json'
        if journal.exists():
            raise ValueError('上一次合入尚未确认，保留候选等待恢复')
        if local(candidate).parent.parent!=repo/'candidates' or candidate.name!='product':
            raise ValueError('候选不在本成品库')
        branch=read(local(candidate.parent/'branch.json'))
        game=branch['game']
        new=describe(candidate,True)
        result=read(candidate/'docs/转换结果.json')
        if (identity(new['game'])!=identity(game) or (game_id and game['id']!=game_id) or
            (expected and new['hash']!=expected) or result.get('archiveRevision')!=branch['revision'] or
            (revision and revision!=branch['revision'])):
            raise ValueError('候选身份、清单或抓取修订不一致，保留当前版')
        old=find(root,game)
        if old:
            old=describe(old['path'],True)
        parent=old['hash'] if old else None
        if parent==new['hash']:
            # 相同清单直接复用，候选本身仍由本次生成器拥有。
            remove_identical(candidate,new)
            return old['path']
        if parent!=branch['base']:
            raise ValueError('合并冲突，转换期间当前版本已变化。请基于最新版重新转换。候选保留在 '+str(candidate))
        if old and old['code'] and new['code'] and old['code']!=new['code']:
            raise ValueError('同一游戏的服务代码发生变化，保留现版等待核对')
        if old and (new['rank']<old['rank'] or any(v and not new['components'].get(k) for k,v in old['components'].items() if new['rank']<2)):
            raise ValueError('新版本验收等级或组件降级，保留现有成品。候选保留在 '+str(candidate))
        from incremental import guard, include_legacy
        include_legacy(old,repo)
        coverage=guard(old,new)
        dest=canonical(root,game)
        if old and old['path']!=dest and dest.exists():
            raise ValueError('目标目录已被占用')
        before=old['files'] if old else {}
        after=new['files']
        backup=version_path(repo,parent) if old else None
        if backup and backup.exists():
            if describe(backup,True)['hash']!=parent:
                raise ValueError('同名历史版本校验失败')
            # 回退后再次替换同一清单也要保留该次独立试玩数据。
            backup=child(repo/'versions',parent+'-'+candidate.parent.name)
        op=dict(candidate=candidate.parent.name,job=job,game=game,revision=branch['revision'],
                previous=old['path'].name if old else None,name=dest.name,parent=parent,result=new['hash'],
                backup=backup.name if backup else None,added=sorted(after.keys()-before.keys()),
                removed=sorted(before.keys()-after.keys()),changed=sorted(k for k in after.keys()&before.keys() if before[k]!=after[k]))
        if coverage:
            op['incremental']=coverage
        write(journal,op)
        try:
            if old:
                old['path'].rename(backup)
            candidate.rename(dest)
            if describe(dest)['hash']!=new['hash']:
                raise ValueError('合并后清单发生变化')
            if not job:
                finish(root,repo,op)
        except Exception:
            undo(root,repo,op)
            raise
        return dest


def deliver(product,root,game,base,revision,defer,source=None):
    candidate=stage(product,root,game,base,revision)
    if source is not None:
        from reader import _index
        index,_=_index(source.resolve())
        if digest(index)!=revision:
            raise ValueError('生成期间抓取归档已更新，未合并。请重新转换最新修订。')
    return candidate if defer else merge(root,candidate)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['merge','recover'])
    parser.add_argument('root',type=Path)
    args=parser.parse_args()
    payload=json.load(sys.stdin)
    try:
        if args.action=='recover':
            recover(args.root,payload)
        else:
            payload['candidate']=Path(payload['candidate'])
            print(json.dumps(str(merge(args.root,**payload)),ensure_ascii=False))
    except Exception as error:
        print(str(error),file=sys.stderr)
        sys.exit(1)
