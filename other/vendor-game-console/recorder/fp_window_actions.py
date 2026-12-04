"""同一录制窗的操作者轮流读取界面，每次观察至多发出一个动作。"""
import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from weakref import WeakValueDictionary


@dataclass
class ActionTurn:
    window: str
    task: asyncio.Task
    sent: bool = False


_current = ContextVar('fp_window_action', default=None)


def current_turn():
    turn = _current.get()
    return turn if turn and turn.task is asyncio.current_task() else None


def available():
    turn = current_turn()
    return turn is None or not turn.sent


def reserve():
    turn = current_turn()
    if turn and turn.sent:
        return False
    if turn:
        turn.sent = True
    return True


class WindowActions:
    def __init__(self):
        self.locks = WeakValueDictionary()

    @asynccontextmanager
    async def observe(self, window):
        active = current_turn()
        if active and active.window == window:
            yield
            return
        lock = self.locks.get(window)
        if lock is None:
            lock = self.locks[window] = asyncio.Lock()
        async with lock:
            token = _current.set(ActionTurn(window,asyncio.current_task()))
            try:
                yield
            finally:
                _current.reset(token)
