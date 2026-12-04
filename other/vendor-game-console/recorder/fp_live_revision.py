"""已测试的转换器版本在独立进程复验当前窗口的输入；浏览器和钱包会话继续使用原实例。"""
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from functools import lru_cache
from pathlib import Path
from threading import Lock
import hashlib
import json
import re

MARKER = Path(__file__).resolve().parents[1] / "instance/worklist/verified-adapter-revision.txt"


def legacy_digest():
    root = MARKER.parents[2]
    digest = hashlib.sha256()
    files = sorted(path for path in (root / "converter").rglob("*")
                   if path.suffix in {".py", ".ts", ".js", ".mjs", ".cjs"} and path.is_file()) + sorted(
        path for path in (root / "recorder").glob("*.py") if not path.name.startswith("test_"))
    for path in files:
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


class RevisionChanged(RuntimeError):
    """源码或发布标记在复验期间发生变化。"""


class RecheckWindow:
    """同一导航共享等待期限。新 Spin 或再次发布不能无限延长等待。"""
    limit = 150
    retry_delay = 5

    def __init__(self):
        self.navigation = None
        self.stamp = ''
        self.next_try = self.started = 0.
        self.attempts = 0
        self.failure = ''
        self.terminal = False

    def assess(self, source, stamp, navigation, revision, inputs, report, clock, *, force=True):
        from fp_rule_readiness import rule_result
        now = clock()
        if self.navigation != navigation or (self.terminal and self.stamp != stamp):
            self.navigation = navigation
            self.started = self.next_try = now
            self.attempts = 0
            self.failure = ''
            self.terminal = False
        if self.stamp != stamp:
            self.next_try = now
        self.stamp = stamp
        remaining = self.limit - (now - self.started)
        if remaining > 0 and now >= self.next_try and not self.terminal:
            self.attempts += 1
            try:
                candidate = recheck(source, stamp, navigation, revision, inputs, timeout=min(100., remaining),force=force)
                if published() != stamp:
                    raise RevisionChanged('原包复验期间发布标记发生变化')
                if (not isinstance(candidate, dict) or candidate.get('source_sha256') != report['source_sha256']
                        or candidate.get('entry_row') != navigation
                        or any(candidate.get(k) != source.identity[k] for k in ('game_id','window_id','batch_id'))):
                    raise RevisionChanged('原包复验未对应当前窗、导航及原始输入')
                self.navigation = None
                return candidate
            except RevisionChanged as exc:
                self.failure = str(exc)
            except TimeoutError:
                self.failure = '复验工作进程等待超时'
            except BrokenProcessPool:
                self.failure = '复验工作进程已退出'
            except (OSError, RuntimeError, ValueError) as exc:
                self.failure = '复验工作进程发生 ' + type(exc).__name__
            self.next_try = clock() + self.retry_delay
        elapsed = max(0.,clock()-self.started)
        self.terminal = self.terminal or elapsed >= self.limit
        if self.terminal:
            status = 'failed'
            reason = f'等待新版复验已满 {self.limit} 秒，保留本窗原件。{self.failure}。'
        else:
            status = 'checking'
            reason = f'等待新版复验，暂停领取新 Spin，已等 {int(elapsed)} 秒。{self.failure}。'
        rule = rule_result(status,reason,entry=navigation,source=report['source_sha256'],spin=report.get('last_spin_row'))
        rule.update(failure_code='adapter_recheck_unavailable',adapter_revision=stamp,
                    recheck_attempts=self.attempts,wait_seconds=int(elapsed),wait_limit=self.limit)
        return {**report,'rule_readiness':rule}


def source_digest():
    from fp_adapter_snapshot import revision
    return revision(MARKER.parents[2])


_worker_root = None
_pinned = None


def verify_source(revision):
    if _worker_root is not None:
        from fp_adapter_snapshot import verify
        verify(_worker_root, revision)
        return
    if legacy_digest() != revision:
        raise RevisionChanged("源码与经过测试的发布摘要不一致")


def published():
    try:
        value = MARKER.read_text("ascii").strip()
    except OSError:
        return ""
    return value if re.fullmatch(r"[0-9a-f]{64}", value) else ""


# 离线回归仍核实当前目录的候选源码。仅常驻录制服务启用已发版本执行路径。
LOADED = published()
_live_recorder = False
_verified_legacy = None
_saw_release = False


def enable_published_workers():
    global _live_recorder, _verified_legacy, _saw_release
    _live_recorder = True
    stamp = published()
    _saw_release = MARKER.exists()
    if stamp and not (MARKER.parent/"adapter-releases"/stamp).exists() and legacy_digest() == stamp:
        _verified_legacy = stamp


def needs_pinned_check(stamp):
    global _saw_release
    if not _live_recorder:
        return False
    if stamp:
        _saw_release = True
    return _saw_release and (not stamp or stamp != _verified_legacy)


_lock = Lock()
_revision = None
_pool = None


@lru_cache(maxsize=8)
def _checker(folder, target_json, window, batch, archive_root):
    from fp_protocol_evidence import ProtocolEvidence
    return ProtocolEvidence(folder, json.loads(target_json), window, batch, archive_root)


def maintenance_wait(folder, report):
    """维护清单只暂停已闭局的下一次操作，保留完整核验结果供恢复和归档复查。"""
    import json
    from pathlib import Path
    if report.get('round_open') is not False or not report.get('last_response_sha256'):
        return report
    path=Path(folder).resolve()
    if path.parent.name!='.fp-pending' or path.name!=report.get('batch_id'):
        return report
    try:
        plan=json.loads((path.parents[3]/'instance/worklist/维护等待结清.json').read_bytes())
        # 过期的维护请求不能在下一次结算时再次拦住健康窗口。
        if 'expiresAt' in plan:
            import time, math
            deadline=plan['expiresAt']
            if type(deadline) not in (int,float) or not math.isfinite(deadline) or time.time()>=deadline:
                return report
        if plan['windows'].get(report['window_id'])!=report['batch_id']:
            return report
    except (KeyError,AttributeError,ValueError,OSError,TypeError):
        return report
    original=report.get('rule_readiness') or {}
    waiting={**original,'action':'wait','reason':'本局已结束，等待工作台保存并更新。'}
    if original.get('status') in ('needs_adapter','failed'):
        waiting['status']='checking'
    return {**report,'before_maintenance':original,'rule_readiness':waiting}


def _check(args, previous, inputs, navigation, revision, stamp=None, *, force=True):
    # 更新期仍在录制的旧父进程只传前五项。子进程仍须核对已发布源码。
    if stamp is None:
        stamp = published()
    verify_source(stamp)
    check = _checker(*args)
    check.navigation = navigation
    check.records = {row["id"]: row for row in inputs}
    entry = check.records.get(navigation)
    if entry:
        from urllib.parse import urlsplit
        check.entry_path = urlsplit(entry["url"]).path
    check.saved_panels.previous = previous
    verified = check.analyze(navigation, revision, inputs, force=force, published_check=False)
    verify_source(stamp)
    return maintenance_wait(args[0],verified)


def _published_group(stamp):
    global _pinned
    from fp_adapter_snapshot import location
    from fp_snapshot_workers import SnapshotWorkers
    pinned = location(MARKER, stamp)
    if pinned.exists():
        with _lock:
            if _pinned is None or _pinned.stamp != stamp:
                if _pinned is not None:
                    _pinned.close()
                _pinned = SnapshotWorkers(pinned, stamp, MARKER)
            return _pinned
    return None


def settlement_check(folder, identity, entry, count, stamp):
    # 对账与规则复验使用同一份已发布解析器。切版期间的结果不能用于解除在途锁。
    if not needs_pinned_check(stamp):
        from fp_spin_settlement import settled_checkpoint
        return settled_checkpoint(folder, identity, entry, count)
    if not stamp or published() != stamp:
        return None
    try:
        group = _published_group(stamp)
        if group is None:
            return None
        proof = group.run(('settlement', folder, identity, entry, count), 12.)
        return proof if published() == stamp else None
    except (OSError, RuntimeError, ValueError):
        return None


def recheck(source, stamp, navigation, revision, inputs, *, timeout=100.,force=True):
    global _pool, _revision
    group = _published_group(stamp)
    if group is not None:
        ident = source.identity
        args = (source.folder, json.dumps(source.target, sort_keys=True), ident["window_id"],
                ident["batch_id"], source.saved_panels.root)
        return group.run((args,source.saved_panels.previous,inputs,navigation,revision,force),timeout)
    # 旧发布只有摘要。历史校验仍须命中原工作树；新版缺少快照时绝不退回可变源码。
    verify_source(stamp)
    with _lock:
        if _revision != stamp or _pool is None:
            if _pool is not None:
                _pool.shutdown(wait=False, cancel_futures=True)
            _pool = ProcessPoolExecutor(max_workers=2)
            _revision = stamp
        ident = source.identity
        args = (source.folder, json.dumps(source.target, sort_keys=True), ident["window_id"],
                ident["batch_id"], source.saved_panels.root)
        pool = _pool
    try:
        future = pool.submit(_check, args, source.saved_panels.previous, inputs, navigation, revision, stamp)
        try:
            return future.result(timeout=timeout)
        except TimeoutError:
            future.cancel()
            raise
    except (BrokenProcessPool, RevisionChanged):
        with _lock:
            if _pool is pool:
                _pool.shutdown(wait=False, cancel_futures=True)
                _pool = None
        raise
