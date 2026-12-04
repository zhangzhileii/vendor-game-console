"""两个录制窗使用同一份可缓存素材，检查真实下载次数与两份归档中的原始字节。"""
import asyncio
import json
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright
from managed_fixture import recorded_workspace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'recorder'))


async def main():
    asset = b'window.originalBytes = "shared-asset";'
    downloads = 0

    async def serve(reader, writer):
        nonlocal downloads
        request = await reader.readuntil(b'\r\n\r\n')
        path = request.split(b' ')[1]
        if path == b'/shared.js':
            downloads += 1
            body, mime, cache = asset, b'text/javascript', b'public,max-age=3600'
        else:
            body = b'<script src="/shared.js"></script>' if path.startswith(b'/game?') else b'<body></body>'
            mime, cache = b'text/html', b'no-store'
        writer.write(b'HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: '+mime+
                     b'\r\nCache-Control: '+cache+b'\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(serve,'127.0.0.1',0)
    origin = 'http://127.0.0.1:'+str(server.sockets[0].getsockname()[1])
    async with server, async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            page = await browser.new_page()
            async with recorded_workspace(page,origin) as recorder:
                await page.goto(origin)
                for i in range(2):
                    wid, token = secrets.token_hex(16), secrets.token_hex(16)
                    await page.evaluate("""async ([wid,token,i]) => {
                      const f=document.createElement('iframe');
                      Object.assign(f.dataset,{windowId:wid,frameToken:token,gameId:'tes-108'});
                      f.name=wid; document.body.appendChild(f);
                      await window.__fpCaptureArm(f);
                      f.src='/game?window='+i;
                    }""",[wid,token,i])
                    await page.frame(name=wid).wait_for_function('window.originalBytes==="shared-asset"')
                    cap = recorder.windows[wid]
                    await recorder.finish(wid)
                    directory = next(cap.folder.parent.parent.glob('PG-*/manifest.json')).parent
                    saved = json.loads((directory/'manifest.json').read_bytes())
                    rows = [r for r in saved['rows'] if r['fp_batch_id']==cap.id and urlsplit(r['url']).path=='/shared.js']
                    assert len(rows)==1 and (directory/rows[0]['body']).read_bytes()==asset
                assert downloads==1, downloads
        finally:
            await browser.close()


if __name__=='__main__':
    asyncio.run(main())
