"""本项目 FP 游戏原件库、已发布目录列表及中断录制恢复。"""
import json
from pathlib import Path
import re
import shutil
from sqlite3 import Error as StorageError

from fp_game_paths import SESSION_ID, checked_directory, fp_catalog, fp_storage_root, header, plain_directory

GAME_ID = re.compile(r'tes-[A-Za-z0-9_-]{1,80}')


def staged_folder(root, sid):
    if not SESSION_ID.fullmatch(sid):
        raise ValueError('FP 窗口编号无效。')
    root = fp_storage_root(root, create=True)
    stage = root / '.fp-pending'
    stage.mkdir(exist_ok=True)
    if not checked_directory(root, stage):
        raise ValueError('FP 暂存位置不可用。')
    return stage / sid


def game_rows(root, active=(), errors=(), open_windows=()):
    root = fp_storage_root(root)
    games = {}

    def entry(target):
        key = target['site']
        return games.setdefault(key, dict(game_id=key, name=target.get('zh') or target.get('name') or key,
            brand=target.get('brand', ''), directory='', available=False, downloadable=False,
            session_count=0, file_count=0, windows=[], errors=[], open_windows=[], panel_evidence=[], archived_windows=[],protocol_evidence=[]))

    if plain_directory(root):
        for game in root.iterdir():
            if game.name.startswith('.') or not checked_directory(root, game):
                continue
            try:
                target, ids, count, windows, evidence, protocol = header(game, with_observations=True)
                if not GAME_ID.fullmatch(target['site']):
                    continue
                row = entry(target)
                if row['directory'] or row['errors']:
                    row.update(directory='', available=False, downloadable=False, panel_evidence=[], protocol_evidence=[],archived_windows=[], archived_batch_ids=[])
                    row['errors'].append('同一游戏编号出现多份目录，请检查原始归档。')
                    continue
                row.update(directory=str(game), available=True, downloadable=True,
                           session_count=len(ids), file_count=count, archived_batch_ids=list(ids),
                           archived_windows=list(windows), panel_evidence=list(evidence),protocol_evidence=list(protocol))
            except (OSError, ValueError, KeyError, TypeError):
                continue  # 正在首次发布时，完整清单可用后再展示。
    for capture in active:
        target = capture.get('target_game') or {}
        if not GAME_ID.fullmatch(str(target.get('site', ''))):
            continue
        row = entry(target)
        if capture['state'] in ('starting', 'recording', 'stopping'):
            evidence = capture.get('panel_evidence', [])
            report=capture.get('protocol_evidence')
            row['windows'].append(dict(id=capture['id'], fp_window_id=capture['fp_window_id'],
                                       state=capture['state'], panel_evidence=evidence,protocol_evidence=report,
                                       previous_panel_kinds=capture.get('previous_panel_kinds',[])))
            if report and not any(r['batch_id']==report['batch_id'] for r in row['protocol_evidence']):
                row['protocol_evidence'].append(report)
            row['panel_evidence'].extend(e for e in evidence if e not in row['panel_evidence'])
        elif capture.get('error'):
            row['errors'].append(capture['error'])
    for target, message in errors:
        if target and GAME_ID.fullmatch(str(target.get('site', ''))):
            entry(target)['errors'].append(message)
    for card in open_windows:
        target = fp_catalog().get(card['gameId'])
        if target and SESSION_ID.fullmatch(card['id']):
            entry(target)['open_windows'].append({k:card[k] for k in ('id','ready','phase','progress') if k in card})
    return sorted(games.values(), key=lambda row: (not bool(row['windows']), row['brand'], row['name']))


def published_directory(root, game_id):
    if not isinstance(game_id, str) or not GAME_ID.fullmatch(game_id):
        raise ValueError('游戏编号无效。')
    for row in game_rows(root):
        if row['game_id'] == game_id and row['downloadable']:
            return Path(row['directory'])
    raise FileNotFoundError('此游戏尚无可用的原始文件。')


def publish_staged(root, source):
    from fp_game_archive import merge_batch
    source = Path(source).absolute()
    if source != staged_folder(root, source.name) or not checked_directory(root, source):
        raise ValueError('只能归集此服务创建的 FP 暂存目录。')
    merge_batch(root, source)
    # merge_batch 成功即代表该来源的正文及清单已持久发布。仅移除本次内部暂存。
    if not checked_directory(root, source):
        raise ValueError('清理前 FP 暂存路径已发生变化。')
    shutil.rmtree(source)


def recover(root):
    """仅恢复本项目已落盘的暂存。旧服务数据由独立迁移命令显式导入。"""
    root = fp_storage_root(root)
    stage = root / '.fp-pending'
    errors = []
    if not checked_directory(root, stage):
        return errors
    for folder in sorted(stage.iterdir()):
        if not SESSION_ID.fullmatch(folder.name) or not checked_directory(stage, folder):
            continue
        target = {}
        try:
            from fp_game_archive import _plain_file
            if not (folder / 'manifest.json').exists():
                from fp_capture_journal import interrupted_manifest
                if not interrupted_manifest(folder):
                    continue
            with _plain_file(folder / 'manifest.json') as stream:
                item = json.load(stream)
            target = item.get('target_game') or {}
            if item.get('state') in ('completed', 'error'):
                publish_staged(root, folder)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, KeyError, TypeError, StorageError) as exc:
            errors.append((target, '归集 ' + folder.name[:8] + ' 失败，原件已保留：' + str(exc)))
    return errors
