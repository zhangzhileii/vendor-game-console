"""随录制追加 HTTP 行索引。录制进程消失后，按最后写全的记录归集原件。"""
import errno
import json
import os
import tempfile
from pathlib import Path


NAME = 'requests.journal'


def _try_lock(stream):
    stream.seek(0)
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError as exc:
        if exc.errno not in (errno.EAGAIN, errno.EACCES, errno.EDEADLK):
            raise
        return False


def append(stream, item):
    stream.write(json.dumps(item, ensure_ascii=False, separators=(',', ':')).encode('utf-8') + b'\n')
    stream.flush()


def start(folder, header):
    stream = (folder / NAME).open('x+b')
    try:
        if not _try_lock(stream):
            raise OSError('无法锁定本窗暂存索引。')
        append(stream, header)
        return stream
    except BaseException:
        stream.close()
        raise


def interrupted_manifest(folder):
    from fp_game_archive import _plain_file, _regular
    path = folder / NAME
    try:
        info = _regular(path)
    except FileNotFoundError:
        return False
    if not info.st_size:  # 创建者取得独占锁后才会写入第一行。
        return False
    with path.open('r+b') as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError('恢复前暂存索引已发生变化。')
        if not _try_lock(stream):
            return False
        final = folder / 'manifest.json'
        if final.exists():
            return True
        first = stream.readline()
        if not first.endswith(b'\n'):
            raise ValueError('暂存索引缺少完整的批次身份。')
        item = json.loads(first)
        if not isinstance(item, dict) or item.get('id') != folder.name or not item.get('fp_window_id'):
            raise ValueError('暂存索引与窗口批次不匹配。')
        pending = folder / 'manifest.pending'
        try:
            with _plain_file(pending) as saved:
                completed = json.load(saved)
        except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
            completed = None
        if (isinstance(completed, dict) and completed.get('id')==item['id'] and
                completed.get('fp_window_id')==item['fp_window_id'] and completed.get('state') in ('completed','error') and
                completed.get('target_game')==item.get('target_game') and isinstance(completed.get('rows'),list)):
            os.replace(pending, final)
            return True
        rows = {}
        for line in stream:
            if not line.endswith(b'\n'):
                break  # 最后一条索引可能只写了一半，保留此前的完整版本。
            row = json.loads(line)
            if not isinstance(row, dict) or type(row.get('id')) is not int or row['id'] < 1:
                raise ValueError('暂存索引含无效行号。')
            rows[row['id']] = row
        for row in rows.values():
            if row['state']=='pending':
                row.update(state='unavailable', error='录制进程已中断，未记录到完整响应。')
        item.update(state='error', end_reason='recorder_interrupted', rows=[rows[n] for n in sorted(rows)],
                    error='录制进程未正常收尾，已从请求索引恢复原件。', panel_evidence=[], protocol_evidence=None)
        if (folder / 'websockets.jsonl').exists():
            with _plain_file(folder / 'websockets.jsonl') as events:
                item['ws_count'] = sum(1 for line in events if line.endswith(b'\n'))
        # 由现有归集流程继续校验文件长度、正文路径及游戏身份。
        with tempfile.NamedTemporaryFile(dir=folder, prefix='.journal-', delete=False) as output:
            temp = Path(output.name)
            try:
                output.write(json.dumps(item, ensure_ascii=False).encode('utf-8'))
                output.flush()
                os.fsync(output.fileno())
            except BaseException:
                output.close()
                temp.unlink(missing_ok=True)
                raise
        try:
            os.replace(temp, final)
        finally:
            temp.unlink(missing_ok=True)
    return True
