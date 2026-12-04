"""两个仅从已发布目录导入的复验进程。通信管道只属于本机父子进程。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
import pickle
from queue import Empty, LifoQueue
import subprocess
import sys
from threading import Lock
import time

from fp_adapter_snapshot import verify


def exchange(child, job):
    try:
        pickle.dump(job, child.stdin, protocol=5)
        child.stdin.flush()
        ok, result = pickle.load(child.stdout)
    except (OSError, EOFError, pickle.UnpicklingError) as exc:
        raise RuntimeError("固定版本复验进程已退出") from exc
    if not ok:
        raise RuntimeError(result)
    return result


def stop(child):
    if child:
        with suppress(OSError):
            child.kill()
        child.wait()
        with suppress(OSError):
            child.stdin.close()
        child.stdout.close()


class SnapshotWorkers:
    def __init__(self, folder, stamp, marker):
        self.folder, self.stamp, self.marker = folder, stamp, marker
        self.idle = LifoQueue()
        for _ in range(2):
            self.idle.put(None)
        self.pipes = ThreadPoolExecutor(max_workers=2)
        self.lock = Lock()
        self.closed = False

    def run(self, job, timeout):
        deadline = time.monotonic() + timeout
        try:
            child = self.idle.get(timeout=timeout)
        except Empty:
            raise TimeoutError("等待空闲复验工作进程超时") from None
        try:
            with self.lock:
                if self.closed:
                    raise RuntimeError("复验版本已经切换")
                if not child:
                    # -I 隔离 cwd、PYTHONPATH 与用户包。只允许快照在进程中提供项目源码。
                    verify(self.folder, self.stamp)
                    boot = "import sys; sys.path.insert(0,sys.argv[1]); from fp_snapshot_workers import worker; worker()"
                    cmd = [sys.executable, "-I", "-B", "-X", "utf8", "-c", boot,
                           str(self.folder / "recorder"), self.stamp, str(self.marker)]
                    child = subprocess.Popen(cmd, cwd=self.folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                work = self.pipes.submit(exchange, child, job)
            try:
                result = work.result(timeout=max(0., deadline-time.monotonic()))
            except BaseException:
                stop(child)
                child = None
                raise
            return result
        finally:
            with self.lock:
                if self.closed:
                    stop(child)
                self.idle.put(None if self.closed else child)

    def close(self):
        with self.lock:
            self.closed = True
            while True:
                try: stop(self.idle.get_nowait())
                except Empty: break
            # 释放等待旧版本的请求。已在计算的请求自行结束并核对发布标记。
            self.idle.put(None)
            self.pipes.shutdown(wait=False, cancel_futures=True)


def worker():
    folder = Path(__file__).resolve().parents[1]
    stamp, marker = sys.argv[2:]
    sys.path.insert(1, str(folder / "converter/lib"))
    from fp_adapter_snapshot import verify
    verify(folder, stamp)
    import fp_live_revision as live
    live.MARKER = Path(marker)
    live._worker_root = folder
    while True:
        try:
            job = pickle.load(sys.stdin.buffer)
        except EOFError:
            return
        try:
            if job[0] == 'settlement':
                from fp_spin_settlement import settled_checkpoint
                report = settled_checkpoint(*job[1:])
            else:
                report = live._check(*job[:5], stamp, force=job[5] if len(job)>5 else True)
                report["recheck_source_revision"] = stamp
            answer = True, report
        except Exception as exc:
            answer = False, "固定版本复验失败："+type(exc).__name__
        pickle.dump(answer, sys.stdout.buffer, protocol=5)
        sys.stdout.buffer.flush()
