"""FP 项目的归档位置、目录身份和本机路径检查。"""
from functools import lru_cache
from threading import Lock
import json
from pathlib import Path
import stat

import re
import unicodedata
from urllib.parse import urlsplit

PROJECT = Path(__file__).resolve().parent.parent
DEFAULT_FP_ROOT = PROJECT / 'game' / 'fp'
ARCHIVE_VERSION = 2
SESSION_ID = re.compile('[0-9a-f]{32}')
INVALID_CHARS = str.maketrans('<>:"/\\|?*', '＜＞：＂／＼｜？＊')
DEVICE = re.compile(r'^(?:CON|NUL|PRN|AUX|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)', re.I)


def _component(value):
    value = unicodedata.normalize('NFC', value).translate(INVALID_CHARS)
    value = ''.join(c for c in value if not unicodedata.category(c).startswith('C'))
    value = value.strip().rstrip(' .')
    if DEVICE.match(value):
        value = '_' + value
    return value


def plain_directory(path):
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISDIR(info.st_mode) and not (
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def checked_directory(root, folder):
    """只允许指定根目录内的实际目录，逐层检查符号链接与目录联接。"""
    root, folder = Path(root).absolute(), Path(folder).absolute()
    try:
        relative = folder.relative_to(root)
    except ValueError:
        return None
    if not relative.parts or any(part in ('.', '..') for part in relative.parts):
        return None
    if not plain_directory(root):
        return None
    current = root
    for part in relative.parts:
        current = current / part
        if not plain_directory(current):
            return None
    try:
        if current.resolve() != root.resolve().joinpath(*relative.parts):
            return None
    except OSError:
        return None
    return current


def archive_directories(root):
    """列出原件目录及 Converted 下的游戏，一律跳过暂存区和目录链接。"""
    root = Path(root)
    if not plain_directory(root):
        return
    parents = [root]
    converted = root / 'Converted'
    if checked_directory(root, converted):
        parents.append(converted)
    for parent in parents:
        for folder in parent.iterdir():
            if folder.name.startswith('.') or folder.name.casefold() == 'converted':
                continue
            if plain_directory(folder):
                yield folder


def named_archive(root, label):
    """供按已知文件夹名载入本地测试材料的工具使用。两处同名时须先核对。"""
    if not label or label.startswith('.') or Path(label).name != label:
        raise ValueError('无效的 FP 游戏目录名。')
    matches = [folder for folder in archive_directories(root) if folder.name == label]
    if len(matches) > 1:
        raise ValueError('两处存在同名 FP 归档，请核对游戏身份。')
    if matches:
        return matches[0]
    missing = Path(root) / label
    if missing.exists() or missing.is_symlink():
        raise ValueError('FP 原件路径不是本机实际目录。')
    return missing


def web_origin(url):
    if not isinstance(url, str) or not url or '\\' in url or any(char.isspace() or ord(char) < 32 for char in url):
        raise ValueError('请输入有效的 HTTP 或 HTTPS 网站地址。')
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None or parts.password is not None:
        raise ValueError('请输入有效的 HTTP 或 HTTPS 网站地址。')
    host = parts.hostname.encode('idna').decode('ascii').lower()
    if ':' in host:
        host = '[' + host + ']'
    if parts.port is not None and parts.port != (443 if parts.scheme == 'https' else 80):
        host += ':' + str(parts.port)
    return parts.scheme + '://' + host


@lru_cache(maxsize=1)
def fp_catalog():
    rows = json.loads((PROJECT / 'tes-catalog.json').read_bytes())['games']
    return {'tes-' + r['externalId']: {'site': 'tes-' + r['externalId'], 'brand': r['brand'],
            'externalId': r['externalId'], 'zh': r['name'], 'name': r.get('nameEn') or r['name']} for r in rows}


def fp_storage_root(root=DEFAULT_FP_ROOT, *, create=False):
    base = Path(root).absolute()
    if any(part.is_symlink() or part.exists() and not plain_directory(part) for part in (base, *base.parents)):
        raise ValueError('FP 存储目录不是本机实际目录。')
    if create:
        base.mkdir(parents=True, exist_ok=True)
    if base.exists() and any(not plain_directory(part) for part in (base, *base.parents)):
        raise ValueError('FP 存储目录不是本机实际目录。')
    return base


def folder_label(target):
    name = _component(target.get('zh') or target['name'])
    brand = _component(target['brand'])
    if not name or not brand:
        raise ValueError('FP 游戏的厂牌或游戏名称为空。')
    return (brand + '-' + name).encode('utf-16le')[:216].decode('utf-16le', errors='ignore').rstrip(' .')


@lru_cache(maxsize=4096)
def _header(path, size, stamp):
    item = json.loads(path.read_bytes())
    archive = item['fp_archive']
    if archive['version'] not in (1, ARCHIVE_VERSION) or not isinstance(archive['session_ids'], list):
        raise ValueError('FP 归档清单版本或批次不完整。')
    target = item['target_game']
    windows, evidence, protocol = [], [], []
    for sid in archive['session_ids']:
        session = archive.get('sessions', {}).get(sid, {})
        wid = session.get('fp_window_id')
        partial=session.get('state')=='error' and session.get('end_reason')=='recorder_interrupted'
        if (not SESSION_ID.fullmatch(str(sid)) or not SESSION_ID.fullmatch(str(wid)) or session.get('id') != sid or not (session.get('state')=='completed' or partial)
                or any(session.get('target_game', {}).get(k) != target.get(k) for k in ('site','brand','externalId'))):
            continue
        windows.append(dict(window_id=wid, batch_id=sid))
        if partial:
            windows[-1]['end_reason']='recorder_interrupted'
            continue
        if session.get('end_reason') in ('workspace_closed','renderer_crashed','browser_disconnected','recorder_shutdown'):
            windows[-1]['end_reason']=session['end_reason']
        report=session.get('protocol_evidence')
        if (isinstance(report,dict) and (report.get('game_id'),report.get('window_id'),report.get('batch_id'))==(target['site'],wid,sid)
                and isinstance(report.get('checks'),dict) and re.fullmatch('[0-9a-f]{64}',str(report.get('source_sha256')))):
            protocol.append(report)
        evidence.extend(e for e in session.get('panel_evidence', []) if isinstance(e, dict)
                        and (e.get('game_id'),e.get('window_id'),e.get('batch_id')) == (target['site'],wid,sid)
                        and e.get('kind') in ('paytable','rules') and re.fullmatch('[0-9a-f]{64}',str(e.get('content_sha256'))))
    return target, tuple(archive['session_ids']), archive['file_count'], windows, evidence, protocol


# lru_cache 允许并发未命中时重复解析。冷启动时多个状态轮询应共享同一次清单读取。
_HEADER_LOCKS = tuple(Lock() for _ in range(64))


def header(folder, *, with_observations=False):
    path = folder / 'manifest.json'
    with _HEADER_LOCKS[hash(path) % len(_HEADER_LOCKS)]:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('FP 归档清单不是本机普通文件。')
        result = _header(path, info.st_size, info.st_mtime_ns)
    return result if with_observations else result[:3]


def directory_for(base, game):
    label = folder_label(game)
    found = []
    if plain_directory(base):
        for child in archive_directories(base):
            try:
                old, _, _ = header(child)
            except (ValueError, OSError, KeyError, TypeError):
                continue
            if old.get('site') == game['site']:
                if old.get('brand') != game['brand'] or old.get('externalId') != game['externalId']:
                    raise ValueError('FP 目录中的游戏编号与厂牌信息冲突。')
                found.append(child)
        if len(found) > 1:
            raise ValueError('同一 FP 编号有多份已发布目录，请核对后合并。')
        if found:
            return found[0]
    namesakes = [g for g in fp_catalog().values() if folder_label(g).casefold() == label.casefold()]
    dest = base / label
    occupied = (dest / 'manifest.json').exists()
    if occupied:
        try:
            old, _, _ = header(dest)
            if not isinstance(old.get('site'), str):
                raise ValueError('已有清单缺少游戏编号。')
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ValueError('FP 已有目录的身份无法核实，请检查原清单。') from exc
    if len(namesakes) > 1 or occupied:
        dest = base / (label + '-' + game['site'])
    if (dest / 'manifest.json').exists():
        raise ValueError('FP 目标目录已被其他清单占用，请检查后重试。')
    return dest
