"""使用隔离的队列响应验证进度、连续人工选择与刷新恢复。"""
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


PUBLIC = Path(__file__).resolve().parents[1] / 'public'
ORIGIN = 'http://127.0.0.1:28331'


def main():
    game = dict(gameId='tes-18', externalId='18', nameZh='逆袭的小红帽', nameEn='Hood vs Wolf', brand='PG')
    checks = dict(archive='passed', client='running')
    job = dict(game, id=42, status='running', progress=16, checks=checks, skipped=[],
               events=[dict(stage='archive', state='passed', message='归档中的游戏编号已吻合。')])
    old = dict(game, id=3, status='success', output='completed/test')
    decisions = [
        dict(id='absent-symbol', stage='client', label='原版符号图', reason='此批缺少一张符号图'),
        dict(id='missing-payout', stage='rules', label='赔付规则', reason='留出样本尚缺派彩'),
    ]
    calls = []

    def pause(condition, progress):
        job.update(status='awaiting_decision', progress=progress, decision=condition, message=condition['reason'])
        checks[condition['stage']] = 'failed'

    def snapshot():
        return dict(jobs=[job,old], running=job['status']=='running')

    def route_request(route):
        name = urlsplit(route.request.url).path
        if name in ('/api/conversion', '/api/conversion/progress'):
            if route.request.method == 'POST':
                payload = route.request.post_data_json
                calls.append(payload)
                assert payload['id'] == 42
                assert job['decision']['id'] == payload['conditionId']
                if payload['action'] == 'skip':
                    job['skipped'].append(job.pop('decision'))
                    checks[job['skipped'][-1]['stage']] = 'skipped'
                    if len(job['skipped']) == 1:
                        pause(decisions[1],58)
                    else:
                        job.update(status='success', progress=100, canPublish=False, canRetry=True, deliveryMode='manual',
                                   components=dict(frontend=True,calculation=False,launch_script=False), output='completed/test',
                                   reportUrl='/api/conversion/jobs/42/report', message='已生成本地文件')
                else:
                    assert payload['action']=='end'
                    job.pop('decision')
                    job.update(status='ended', canRetry=True, message='已结束本次转换。')
            result=snapshot()
            if name == '/api/conversion':
                result['games']=[dict(game, canQueue=False)]
            return route.fulfill(json=result)
        if name == '/api/catalog':
            return route.fulfill(json=dict(games=[]))
        if name == '/api/publication':
            return route.fulfill(json=dict(environments=[], jobs=[]))
        if name == '/api/analysis/games':
            return route.fulfill(json=dict(summary=dict(total=1,archiveGames=0,products=0,fullVerified=0,unlisted=None),
                tickets={},capture=dict(phases={},pendingSettlement=0),groups=[],games=[]))
        if name in ('/conversion.html','/conversion.css','/conversion.js','/publication.js','/acceptance.js',
                    '/game-cover.css','/game-cover.js','/game-overview.js','/style.css'):
            return route.fulfill(path=PUBLIC/name[1:])
        return route.abort()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={'width':1280,'height':850})
        page.route('**/*', route_request)
        page.goto(ORIGIN+'/conversion.html#running-queues')
        current=page.locator('#job-42')
        expect(current.locator('progress')).to_have_attribute('value','16')
        expect(current.get_by_text('归档中的游戏编号已吻合。')).to_be_visible()
        pause(decisions[0],16)
        expect(current.get_by_text('未通过 · 原版符号图')).to_be_visible()
        expect(page.locator('#start-conversion')).to_be_disabled()
        page.locator('#job-filter').select_option('success')
        expect(current).to_have_count(0)
        page.locator('#locate-decision').click()
        expect(current).to_be_focused()
        current.get_by_text('诊断操作',exact=True).click()
        current.get_by_role('button',name='跳过此项并继续诊断').click()
        expect(current.get_by_text('未通过 · 赔付规则')).to_be_visible()
        page.reload()
        expect(current.get_by_text('已跳过 · 原版符号图：此批缺少一张符号图')).to_be_visible()
        page.set_viewport_size({'width':375,'height':812})
        expect(current.get_by_role('button',name='结束转换')).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        current.get_by_text('诊断操作',exact=True).click()
        current.get_by_role('button',name='跳过此项并继续诊断').click()
        expect(current.locator('.pill')).to_have_text('转换成功 · 跳过 2 项')
        expect(current.get_by_text('下载转换报告（含跳过项）')).to_be_visible()
        expect(current.get_by_text('计算服务 · 未导出')).to_be_visible()
        expect(current.get_by_role('button',name='重新验证')).to_be_visible()
        expect(current.locator('.publication-row')).to_have_count(0)
        pause(decisions[1],58)
        page.reload()
        current.get_by_role('button',name='结束转换').click()
        expect(current.locator('.pill')).to_have_text('已结束转换')
        expect(current.get_by_role('button',name='重新验证')).to_be_visible()
        assert [(p['action'],p['conditionId']) for p in calls] == [
            ('skip','absent-symbol'),('skip','missing-payout'),('end','missing-payout')]
        browser.close()


if __name__ == '__main__':
    main()
