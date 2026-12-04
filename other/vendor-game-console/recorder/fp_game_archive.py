"""将已结束的 FP 窗口合并到单游戏清单；相同 SHA-256 的原始字节只写入一次。"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import fp_game_paths
from fp_body_types import URL_EXTENSIONS, body_extension, declared_extension
from fp_game_paths import SESSION_ID, checked_directory, directory_for, fp_catalog, fp_storage_root, plain_directory, web_origin
from manual_har import _entry


DIGEST = re.compile('[a-f0-9]{64}')
EVENT_FILES = ('websockets.jsonl', 'decoded-rounds.jsonl')
BLOCK = 1024 * 1024
# 已运行的录制器可能到第一次保存时才导入本模块，沿用该进程已加载的目录读取器所支持的格式。
WRITE_VERSION = getattr(fp_game_paths, 'ARCHIVE_VERSION', 1)


def _regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError('归档文件必须为本机普通文件。')
    return info


def _plain_file(path):
    info = _regular(path)
    stream = path.open('rb')
    if not os.path.samestat(info, os.fstat(stream.fileno())):
        stream.close()
        raise ValueError('归档文件在打开时已被替换。')
    return stream


def _folder(path):
    path.mkdir(exist_ok=True)
    if not plain_directory(path):
        raise ValueError('归档位置不是实际目录。')
    return path


def _target(target):
    site = target.get('site') if isinstance(target, dict) else target
    game = fp_catalog().get(site) if isinstance(site, str) else None
    if (not game or isinstance(target, dict) and
            any(target.get(k) != game[k] for k in ('brand', 'externalId'))):
        raise ValueError('FP 游戏品牌或编号与厂商目录不匹配。')
    return game


def game_directory(fp_root, target_game):
    game = _target(target_game)
    return directory_for(fp_storage_root(fp_root), game)


def _source(root, folder):
    source = checked_directory(root, folder)
    if not source or not SESSION_ID.fullmatch(source.name):
        raise ValueError('无法确认 FP 批次来源。')
    with _plain_file(source / 'manifest.json') as stream:
        raw = stream.read()
    item = json.loads(raw)
    if (not isinstance(item, dict) or item.get('id') != source.name or
            not SESSION_ID.fullmatch(str(item.get('fp_window_id', ''))) or
            item.get('state') not in ('completed', 'error') or not isinstance(item.get('rows'), list)):
        raise ValueError('FP 批次身份无效或仍在录制。')
    site = item.get('capture_site')
    if (web_origin(site) != site or urlsplit(site).hostname not in ('127.0.0.1', 'localhost', '::1') or
            web_origin(item.get('url')) != site):
        raise ValueError('FP 批次未绑定本机工作台。')
    if source.relative_to(root).parts != ('.fp-pending', source.name):
        raise ValueError('该目录不是本项目的 FP 暂存目录。')
    if not isinstance(item.get('target_game'), dict):
        raise ValueError('FP 批次缺少游戏身份。')
    return source, item, _target(item['target_game']), hashlib.sha256(raw).hexdigest()


def _walk(source):
    for entry in sorted(source.iterdir()):
        if plain_directory(entry):
            yield from _walk(entry)
        else:
            _regular(entry)
            yield entry


def _hash(stream, copy=None):
    digest = hashlib.sha256()
    while chunk := stream.read(BLOCK):
        digest.update(chunk)
        if copy:
            copy.write(chunk)
    return digest.hexdigest()


def _extension_index(meta):
    if meta['version'] == 1:
        return {}
    extensions = meta.get('object_extensions')
    if (meta['version'] != 2 or not isinstance(extensions, dict) or
            any(not DIGEST.fullmatch(key) or key not in meta['objects'] or not isinstance(ext, str)
                or ext not in URL_EXTENSIONS for key, ext in extensions.items())):
        raise ValueError('FP 正文后缀索引无效。')
    return extensions


def _object_name(key, extensions):
    if not isinstance(key, str) or not DIGEST.fullmatch(key):
        raise ValueError('FP 正文引用无效。')
    return key + extensions.get(key, '.bin')


def _ingest(file, bodies, cache, extensions, verified, declared):
    """先算摘要，已有正文每次归集只核验一次；仅新正文需要写盘。"""
    with _plain_file(file) as src:
        before = os.fstat(src.fileno())
        key = _hash(src)
        after = os.fstat(src.fileno())
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('源文件在归集期间发生变化。')
        # 已发布的哈希始终复用原路径，包括旧版归档的 .bin。
        if key not in cache and WRITE_VERSION >= 2:
            src.seek(0)
            ext = body_extension(src.read(256), declared)
            if ext != '.bin':
                extensions[key] = ext
        target = bodies / _object_name(key, extensions)
        if key not in verified:
            if target.exists():
                with _plain_file(target) as saved:
                    if _hash(saved) != key:
                        raise ValueError('已保存的正文校验失败。')
            else:
                src.seek(0)
                tmp = tempfile.NamedTemporaryFile(dir=bodies, prefix='.pending-', delete=False)
                try:
                    with tmp:
                        if _hash(src, tmp) != key:
                            raise ValueError('源文件在归集期间发生变化。')
                        tmp.flush()
                        os.fsync(tmp.fileno())
                    os.replace(tmp.name, target)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
            verified.add(key)
        cache[key] = before.st_size
        return key, before.st_size


def _event_rows(stream, session):
    partial = session.get('end_reason')=='recorder_interrupted' and session.get('state')=='error'
    for line in stream:
        if partial and not line.endswith(b'\n'):
            break  # 强制中断时的半行保留在原始文件，导出的事件流只包含写全的记录。
        row = json.loads(line)
        if not isinstance(row,dict):
            raise ValueError('FP 协议事件文件含无效记录。')
        yield row


def _body_files(source, item, bodies, cache, extensions):
    files, sizes, extras = {}, {}, {}
    verified = set()
    hints = dict.fromkeys(EVENT_FILES, '.jsonl')
    for row in item['rows']:
        if not isinstance(row, dict):
            raise ValueError('FP 清单包含无效 HTTP 记录。')
        if isinstance(row.get('body'), str):
            hints[row['body']] = declared_extension(row.get('mime'), row.get('url'))
        if isinstance(row.get('request_body'), str):
            media = next((h.get('value') for h in row.get('request_headers') or []
                          if isinstance(h, dict) and str(h.get('name')).lower() == 'content-type'), '')
            hints[row['request_body']] = declared_extension(media)
    # 优先归集类型已知的文件，同一正文同时出现在响应和未知类型请求中时仍只存一份。
    names = (p.relative_to(source).as_posix() for p in _walk(source))
    for name in sorted(names, key=lambda n: hints.get(n, '.bin') == '.bin'):
        file = source / name
        if name in ('manifest.json', 'manifest.pending', 'requests.journal', 'capture.zip') or name.startswith('.journal-') or re.fullmatch(r'archive-[a-f0-9]{32}\.part', name):
            continue
        if name == 'network.har':
            # 原 18096 HAR 的条目由 manual_har._entry 从索引和原字节生成；在导出时重新流式写出。
            continue
        key, size = _ingest(file, bodies, cache, extensions, verified, hints.get(name, '.bin'))
        files[name], sizes[name] = key, size
        if not name.startswith('bodies/'):
            extras[name] = key
        if name in EVENT_FILES:
            with _plain_file(bodies / _object_name(key, extensions)) as source_events:
                for _ in _event_rows(source_events,item):
                    pass
    rows = []
    ids = set()
    for original in item['rows']:
        row = dict(original)
        rid = row.get('id')
        if type(rid) is not int or rid < 1 or rid in ids:
            raise ValueError('FP 清单包含无效或重复 HTTP 行号。')
        ids.add(rid)
        row.update(fp_batch_id=item['id'], fp_row_id=rid)
        for field in ('body', 'request_body'):
            name = row.pop(field, None)
            if name is None:
                if field == 'body':
                    row[field] = None
                continue
            if not isinstance(name, str) or not name.startswith('bodies/') or name not in files:
                raise ValueError('FP 清单引用了不存在的原始正文。')
            key = files[name]
            if field == 'body':
                if row.get('size') != sizes[name]:
                    raise ValueError('FP 响应正文与清单的长度不一致。')
                row.update(body='bodies/' + _object_name(key, extensions), sha256=key, fp_body_file=name)
            else:
                row['fp_request_body_sha256'] = key
                row['fp_request_body_file'] = name
        rows.append(row)
    return rows, files, extras


def _versions(rows):
    versions = defaultdict(lambda: defaultdict(set))
    for row in rows:
        if (row.get('method') != 'GET' or row.get('state') != 'complete' or row.get('status') != 200 or
                not row.get('sha256') or not isinstance(row.get('url'), str)):
            continue
        parts = urlsplit(row['url'])
        if (any(term in parts.path.lower() for term in ('/api/', '/game-api/', '/web-api/')) or
                row.get('type') not in ('document', 'script', 'stylesheet', 'image', 'font', 'media')
                and not re.search(r'\.(?:js|css|wasm|json|bin|png|atlas|mp3|ogg|ttf|woff2?)$', parts.path, re.I)):
            continue
        url = parts._replace(query='', fragment='').geturl()
        versions[url][row['sha256']].add(row['fp_batch_id'])
    return [{'url': url, 'versions': [{'sha256': digest, 'session_ids': sorted(sids)}
             for digest, sids in sorted(values.items())]} for url, values in sorted(versions.items()) if len(values) > 1]


def _manifest(folder):
    with _plain_file(folder / 'manifest.json') as stream:
        return json.load(stream)


def _save(folder, item):
    tmp = tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=folder, prefix='.pending-', delete=False)
    try:
        with tmp:
            json.dump(item, tmp, ensure_ascii=False, separators=(',', ':'))
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, folder / 'manifest.json')
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def _summary(item):
    meta = item['fp_archive']
    return {**{k: meta[k] for k in ('session_ids', 'file_count', 'byte_count')},
            'row_count': len(item['rows']), 'conflict_count': len(meta['conflicts']),
            'game_id': item['target_game']['site']}


def _prune_pending(folder, objects):
    """仅在持有该游戏写锁时清理崩溃遗留和本次失败新增的未发布文件。"""
    for parent in (folder, folder / 'bodies'):
        for file in parent.iterdir():
            generated = (file.name.startswith('.pending-') or parent.name == 'bodies'
                         and (file.suffix == '.bin' or file.suffix in URL_EXTENSIONS)
                         and DIGEST.fullmatch(file.stem) and file.stem not in objects)
            if generated:
                _regular(file)
                file.unlink()


@contextmanager
def _game_lock(base, game):
    locks = _folder(base / '.fp-archive-locks')
    lock_path = locks / (game['site'] + '.sqlite')
    if lock_path.exists():
        _regular(lock_path)
    connection = sqlite3.connect(lock_path, timeout=120)
    try:
        connection.execute('BEGIN IMMEDIATE')
        yield
    finally:
        connection.close()


def _validate_archive(folder, game):
    item = _manifest(folder)
    if _target(item['target_game'])['site'] != game['site'] or item['fp_archive']['version'] not in (1, 2):
        raise ValueError('旧、新目录的游戏身份或归档版本不一致。')
    meta = item['fp_archive']
    objects = meta['objects']
    if (not isinstance(objects, dict) or len(objects) != meta['file_count'] or
            any(type(n) is not int or n < 0 for n in objects.values()) or sum(objects.values()) != meta['byte_count'] or
            set(meta['session_ids']) != set(meta['sessions']) or not isinstance(item['rows'], list)):
        raise ValueError('FP 归档清单的批次或正文统计不完整。')
    extensions = _extension_index(meta)
    for sid, session in meta['sessions'].items():
        if (not SESSION_ID.fullmatch(sid) or session.get('id') != sid or
                any(v not in objects for v in (*session['files'].values(), *session['attachments'].values()))):
            raise ValueError('FP 批次引用的原件不存在。')
    for number, row in enumerate(item['rows'], 1):
        key = row.get('sha256')
        if (row.get('id') != number or row['fp_batch_id'] not in meta['sessions'] or
                key is not None and row.get('body') != 'bodies/' + _object_name(key, extensions) or
                any(row.get(field) is not None and row[field] not in objects
                    for field in ('sha256', 'fp_request_body_sha256'))):
            raise ValueError('FP 网络记录的批次或正文引用不符。')
    for _ in _walk(folder):
        pass  # 整目录移动前逐项确认普通文件或实际子目录，拒绝迁入外部链接。
    for key, size in objects.items():
        with _plain_file(_blob(folder, key, extensions)) as stream:
            if os.fstat(stream.fileno()).st_size != size or _hash(stream) != key:
                raise ValueError('FP 归档正文摘要或大小不符，保留原目录。')
    return item


def migrate_game(root, fp_root, game):
    """先验证整份旧归档，同卷直接改目录名；已有不同目标时保留双方。"""
    root = Path(root).absolute()
    game = _target(game)
    old = root / 'fp-games' / game['brand'] / game['site']
    if not old.exists():
        return None
    base = fp_storage_root(fp_root, create=True)
    with _game_lock(root, game), _game_lock(base, game):
        if not old.exists():
            return directory_for(base, game)
        if not checked_directory(root, old):
            raise ValueError('旧 FP 目录不是实际目录。')
        _validate_archive(old, game)
        dest = directory_for(base, game)
        if dest.exists():
            raise ValueError(f'新旧 FP 目录同时存在，已保留双方以供核对：{old}、{dest}。')
        if old.stat().st_dev != base.stat().st_dev:
            raise ValueError('新旧 FP 目录不在同一卷，无法原子迁移，已保留原目录。')
        old.rename(dest)
        return dest


def merge_batch(fp_root, batch_folder):
    """归集本项目已保存的 FP 窗口；先发布原始字节，再发布累计清单。"""
    root = fp_storage_root(fp_root)
    source, item, game, fingerprint = _source(root, Path(batch_folder).absolute())
    base = fp_storage_root(root, create=True)
    with _game_lock(base, game):
        folder = _folder(directory_for(base, game))
        bodies = _folder(folder / 'bodies')
        return _merge(folder, bodies, source, item, game, fingerprint)


def _merge(folder, bodies, source, item, game, fingerprint):
    published = None
    try:
        sid = item['id']
        if (folder / 'manifest.json').exists():
            merged = _manifest(folder)
            if merged['target_game']['site'] != game['site'] or merged['fp_archive']['version'] not in (1, WRITE_VERSION):
                raise ValueError('已有 FP 游戏目录的清单身份或版本不一致。')
        else:
            merged = {'id': hashlib.sha256(game['site'].encode()).hexdigest()[:32],
                      'url': item['url'], 'capture_site': item['capture_site'], 'target_game': game,
                      'display_name': game['zh'], 'state': 'completed', 'rows': [],
                      'fp_archive': {'version': 1, 'sessions': {}, 'objects': {}}}
        meta = merged['fp_archive']
        extensions = dict(_extension_index(meta))
        published = meta['objects']
        _prune_pending(folder, published)
        previous = meta['sessions'].get(sid)
        if previous and previous['manifest_sha256'] != fingerprint:
            raise ValueError('同一 FP 批次 ID 的原清单已改变。')
        # 未提交的正文没有任何索引引用，下次重试会校验并复用。永远先发布正文，再一次替换清单。
        cache = dict(meta['objects'])
        rows, files, extras = _body_files(source, item, bodies, cache, extensions)
        har_hash = None
        if (source / 'network.har').exists():
            with _plain_file(source / 'network.har') as har:
                har_hash = _hash(har)
            if not previous or previous.get('har_sha256') != har_hash:
                verification = hashlib.sha256()
                _write_har(verification.update, folder, rows, {sid: item}, extensions, annotated=False)
                if verification.hexdigest() != har_hash:
                    raise ValueError('源 HAR 与原 18096 记录重建的字节不一致，已保留旧批次。')
        if previous:
            if previous['files'] != files or previous.get('har_sha256') != har_hash:
                raise ValueError('同一 FP 批次 ID 的源文件已改变。')
            return _summary(merged)
        session = {k: v for k, v in item.items() if k != 'rows'}
        session.update(manifest_sha256=fingerprint, har_sha256=har_hash, files=files, attachments=extras)
        meta['sessions'][sid] = session
        meta['session_ids'] = sorted(meta['sessions'], key=lambda s: (meta['sessions'][s].get('created') or '', s))
        for row in rows:
            row['id'] = len(merged['rows']) + 1
            merged['rows'].append(row)
        if WRITE_VERSION >= 2:
            meta.update(version=WRITE_VERSION, object_extensions=extensions)
        meta.update(objects=cache, file_count=len(cache), byte_count=sum(cache.values()),
                    conflicts=_versions(merged['rows']))
        merged.update(created=meta['sessions'][meta['session_ids'][0]].get('created'),
                      ws_count=sum(s.get('ws_count', 0) for s in meta['sessions'].values()))
        _save(folder, merged)
        return _summary(merged)
    except BaseException:
        if published is not None:
            committed = _manifest(folder)['fp_archive']['objects'] if (folder / 'manifest.json').exists() else {}
            _prune_pending(folder, committed)
        raise


class _RowBodies:
    """为原 HAR 写入器解析每条记录的旧式数值文件名，免于在磁盘重建批次目录。"""
    def __init__(self, folder, row, extensions):
        self.folder = folder
        self.aliases = {}
        self.row = dict(row)
        for key, digest in (('body', row.get('sha256')), ('request_body', row.get('fp_request_body_sha256'))):
            if digest:
                name = f'bodies/{row["id"]:06d}' + ('.request.bin' if key == 'request_body' else '.bin')
                self.row[key] = name
                self.aliases[name] = _blob(folder, digest, extensions)

    def __truediv__(self, name):
        return self.aliases[name]


def _blob(folder, digest, extensions):
    if not plain_directory(folder / 'bodies'):
        raise ValueError('FP 正文引用无效。')
    return folder / 'bodies' / _object_name(digest, extensions)


def _write_har(write, folder, rows, sessions, extensions, *, annotated):
    write(b'{"log":{"version":"1.2","creator":{"name":"Response Capture","version":"1"},"entries":[')
    first = True
    for row in rows:
        mapped = _RowBodies(folder, row, extensions)
        sid = row['fp_batch_id']
        session = sessions[sid]
        entry = _entry(mapped, mapped.row, session.get('created'))
        if entry is not None:
            if annotated:
                entry.update(fp_batch_id=sid, fp_window_id=session['fp_window_id'], fp_row_id=row['fp_row_id'])
            if not first:
                write(b',')
            first = False
            write(json.dumps(entry, ensure_ascii=True, separators=(',', ':')).encode('ascii'))
    write(b']}}')


class ArchiveSnapshot:
    def __init__(self, folder):
        self.folder = folder
        with _plain_file(folder / 'manifest.json') as stream:
            self.raw = stream.read()
        self.manifest = json.loads(self.raw)
        self.extensions = _extension_index(self.manifest['fp_archive'])
        self.summary = _summary(self.manifest)

    def zip_members(self):
        yield 'manifest.json', self.raw
        for digest in sorted(self.manifest['fp_archive']['objects']):
            path = _blob(self.folder, digest, self.extensions)
            _regular(path)
            yield 'bodies/' + path.name, path

    def write_har(self, stream):
        _write_har(stream.write, self.folder, self.manifest['rows'], self.manifest['fp_archive']['sessions'], self.extensions,
                   annotated=True)

    def write_events(self, stream, name):
        meta = self.manifest['fp_archive']
        for sid in meta['session_ids']:
            session = meta['sessions'][sid]
            digest = session['attachments'].get(name)
            if digest:
                with _plain_file(_blob(self.folder, digest, self.extensions)) as src:
                    for row in _event_rows(src,session):
                        row.update(fp_batch_id=sid, fp_window_id=session['fp_window_id'])
                        stream.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')).encode('utf-8') + b'\n')


def read_snapshot(game_folder):
    return ArchiveSnapshot(Path(game_folder))


def write_archive_zip(game_folder, output, *, include_har=False):
    snap = read_snapshot(game_folder)
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for name, item in snap.zip_members():
            if isinstance(item, bytes):
                archive.writestr(name, item)
            else:
                with _plain_file(item) as src, archive.open(name, 'w', force_zip64=True) as dst:
                    shutil.copyfileobj(src, dst, BLOCK)
        for name in EVENT_FILES:
            if any(name in session['attachments'] for session in snap.manifest['fp_archive']['sessions'].values()):
                with archive.open(name, 'w', force_zip64=True) as dst:
                    snap.write_events(dst, name)
        if include_har:
            with archive.open('network.har', 'w', force_zip64=True) as dst:
                snap.write_har(dst)
    return snap.summary
