"""同窗两个轮询不能同时操作，下一动作按最新状态决定。"""
import asyncio
import unittest

import fp_window_actions as actions


class WindowActionsTest(unittest.IsolatedAsyncioTestCase):
    async def test_competing_observers_and_independent_windows(self):
        scheduler=actions.WindowActions()
        entered,release=asyncio.Event(),asyncio.Event()
        observed=[]
        async def first():
            async with scheduler.observe('第一个窗口'):
                self.assertTrue(actions.reserve())
                async with scheduler.observe('第一个窗口'):
                    self.assertFalse(actions.reserve())
                entered.set()
                await release.wait()
                observed.append('规则已采集')
        async def next_step():
            async with scheduler.observe('第一个窗口'):
                self.assertEqual(observed,['规则已采集'])
                self.assertTrue(actions.reserve())
                observed.append('关闭规则页')
        task=asyncio.create_task(first())
        await entered.wait()
        waiting=asyncio.create_task(next_step())
        async with scheduler.observe('第二个窗口'):
            self.assertTrue(actions.reserve())
            await asyncio.sleep(0)
            self.assertFalse(waiting.done())
        release.set()
        await asyncio.gather(task,waiting)
        self.assertEqual(observed,['规则已采集','关闭规则页'])
