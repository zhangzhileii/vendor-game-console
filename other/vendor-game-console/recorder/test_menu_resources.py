"""规则图必须来自本次归档，同时核对静态文档与动态菜单两种入口。"""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

LIB = Path(__file__).resolve().parents[1] / 'converter/lib'
sys.path.insert(0, str(LIB))
from menu_resources import localize_document, localize_html
from ways_engine import CaptureGap


class MenuResourceTests(unittest.TestCase):
    base = 'https://game.test/3/rules.css'
    routes = {'https://pics.test/rules/icon.webp':'/3/captured-menu/aa.png',
              'https://second.test/rules/icon.webp':'/3/captured-menu/bb.png',
              'https://game.test/3/icon.jpg':'/3/icon.png'}

    def test_styles_and_rule_json_resolve_full_source(self):
        raw = b""".a{background:url(//pics.test/rules/icon.webp?rev=9)}
                  .b{background:url('https://second.test/rules/icon.webp')}
                  .c{background:url(icon.jpg)} .d{background:url(rules_img.02af3.png)}"""
        result = localize_document(raw, '.css', self.base, self.routes)
        for url in [*self.routes.values(), 'rules_img.02af3.png']:
            self.assertIn(url.encode(), result)
        self.assertNotIn(b'pics.test', result)
        doc = {'rules':[{'img_src':'//pics.test/rules/icon.webp?rev=9'}, {'img_src':['paytable_symbols wild']}]}
        result = json.loads(localize_document(json.dumps(doc).encode(),'.json',self.base,self.routes))
        self.assertEqual(result['rules'][0]['img_src'],'/3/captured-menu/aa.png')
        self.assertEqual(result['rules'][1],doc['rules'][1])

    def test_missing_origin_never_borrows_an_identically_named_image(self):
        with self.assertRaisesRegex(CaptureGap, 'different.test/rules/icon.webp'):
            localize_document(b'.a{background:url(//different.test/rules/icon.webp?private=value)}',
                              '.css',self.base,self.routes)

    def test_original_html_with_script_and_responsive_pictures(self):
        script = """<script>const literal = '<img src="https://unused.test/rules/fake.png">';</script>"""
        original = script + """<style>.rule{background:url(//pics.test/rules/icon.webp)}</style>
        <picture><source srcset="icon.jpg 1x, https://second.test/rules/icon.webp 2x">
        <img src='//pics.test/rules/icon.webp'></picture>"""
        from captured_client import _Page
        page = _Page()
        page.feed(original)
        self.assertIn('//pics.test/rules/icon.webp', page.refs)
        self.assertIn('https://second.test/rules/icon.webp', page.refs)
        self.assertNotIn('https://unused.test/rules/fake.png', page.refs)
        result = localize_html(original, self.base, self.routes)
        self.assertTrue(result.startswith(script))
        self.assertIn('srcset="/3/icon.png 1x, /3/captured-menu/bb.png 2x"',result)
        self.assertIn('src="/3/captured-menu/aa.png"',result)
        self.assertNotIn('pics.test',result)


class MenuBrowserTests(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_keeps_each_panels_last_stage_and_confirmed_clicks(self):
        from converter import menu_check

        async def interrupted(browser, site, kind, index, progress):
            progress['actions'].extend(['menu', kind])
            progress['stage'] = '遍历面板并核对配图'
            if kind == 'rules':
                raise TimeoutError()
            raise menu_check.Error('页面已关闭')

        with patch.object(Path, 'read_bytes', return_value=b'{"resources":[]}'), patch.object(menu_check, 'panel', interrupted):
            results = await menu_check.check_menus(None, 'http://127.0.0.1:19876')
        for kind, result in results.items():
            self.assertEqual(result['status'], 'unverified')
            self.assertEqual(result['actions'], ['menu', kind])
            self.assertIn('遍历面板并核对配图', result['reason'])
        self.assertIn('70 秒', results['rules']['reason'])
        self.assertNotIn('70 秒', results['paytable']['reason'])

    async def test_runtime_images_markup_styles_and_missing_images_use_only_local_routes(self):
        origin = 'http://127.0.0.1:19876'
        external = 'https://pics.test/rules/icon.webp'
        path = '/3/captured-menu/icon.png'
        script = (LIB/'typescript/frontend/local-bootstrap.js').read_text('utf8')
        for marker, value in {'__API_DOMAIN__':'fixture','__IMAGE_MAP__':{},'__API_PATHS__':{},
                              '__ASSET_PATHS__':{path:1},'__SOURCE_ROUTES__':{external:path}}.items():
            script = script.replace(marker,json.dumps(value))
        requests = []
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            try:
                page = await browser.new_page()
                async def serve(route):
                    req = route.request.url
                    requests.append(req)
                    if req == origin+'/3/index.html':
                        await route.fulfill(content_type='text/html',body='<script src="/local-bootstrap.js"></script><main></main>')
                    elif req == origin+'/local-bootstrap.js':
                        await route.fulfill(content_type='text/javascript',body=script)
                    else:
                        await route.fulfill(status=404,body='')
                await page.route('**/*',serve)
                await page.goto(origin+'/3/index.html')
                urls = await page.evaluate("""([src, missing]) => {
                  const root=document.querySelector('main');
                  root.innerHTML='<img src="'+src+'?session=private"><picture><source srcset="'+src+' 2x"></picture>';
                  const style=document.createElement('style');
                  style.textContent='main{background-image:url('+src+')}';
                  document.head.appendChild(style);
                  root.insertAdjacentHTML('beforeend','<img src="'+missing+'?private=1">');
                  const pic=new Image();pic.src=src;root.appendChild(pic);
                  return [root.firstChild.src,root.querySelector('source').srcset,getComputedStyle(root).backgroundImage,pic.src];
                }""",[external,'https://other.test/rules/icon.webp'])
                await page.wait_for_load_state('networkidle')
                self.assertEqual(urls,[origin+path,origin+path+' 2x','url("'+origin+path+'")',origin+path])
                self.assertIn(origin+path,requests)
                self.assertIn(origin+'/__missing_capture__/other.test/rules/icon.webp',requests)
                self.assertTrue(all(urlsplit(url).netloc == urlsplit(origin).netloc for url in requests))
                self.assertFalse(any('private' in url for url in requests))
            finally:
                await browser.close()
