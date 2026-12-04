"""从真实工作台页面操作厂商连接按钮，使用隔离的 TES 签发与钱包。"""
import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright, expect
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'recorder'))
from fp_workspace_browser import launch_browser


async def verify(origin):
    async with async_playwright() as pw:
        browser = await launch_browser(pw, headless=True)
        try:
            page = await browser.new_page()
            await page.goto(origin)
            badge = page.locator('#network')
            button = page.get_by_role('button', name='连接厂商', exact=True)
            await expect(badge).to_have_text('厂商连接待验证')
            await expect(button).to_be_enabled()
            await page.locator('#game').select_option('tes-108')
            await button.click()
            await expect(badge).to_have_text('厂商已连接')
            urls=page.locator('#vendor-urls pre')
            await expect(urls).to_contain_text('/api/v1/callbacks/fp/cashTransferInOut')
            await expect(urls).not_to_contain_text('/api/v1/callbacks/fp/preBetDecision')
            await page.reload()
            await expect(badge).to_have_text('厂商已连接')
            await page.locator('#game').select_option('tes-123')
            await button.click()
            await expect(badge).to_have_text('厂商白名单拒绝（9000）')
            await expect(page.locator('#vendor-signing')).to_contain_text('API 白名单校验失败')
            await expect(page.locator('#vendor-address')).to_contain_text('TES')
            await expect(page.locator('article.game-window')).to_have_count(0)
            await expect(page.locator('#queue-list .batch-row')).to_have_count(0)
        finally:
            await browser.close()


if __name__ == '__main__':
    asyncio.run(verify(sys.argv[1]))
