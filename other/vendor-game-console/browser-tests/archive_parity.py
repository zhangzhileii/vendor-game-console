"""比较非 FP 单窗原始采集和 FP 同款一窗、十窗的累计归档。"""

import asyncio
import base64
import hashlib
import io
import json
import ssl
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import async_playwright

if '--legacy' in sys.argv:
    # 历史基线只读旧实现，在独立进程中执行，不启动旧服务。
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'capture'/'response-capture'))
    import app
    from manual_har import write_page_har
else:
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'recorder'))
    import capture_runtime as app
    from fp_game_archive import write_archive_zip
    from fp_workspace_browser import launch_browser
    from fp_game_library import game_rows, published_directory
    from fp_game_paths import DEFAULT_FP_ROOT
    from fp_workspace_capture import attach_workspace
    from managed_fixture import enqueue_batch


GAME = "https://game.qa.invalid"
SHARED = bytes(range(256)) * 17


class FixtureServer(ThreadingHTTPServer):
    request_queue_size = 128

    def process_request_thread(self, request, client_address):
        # 十个 Chromium 窗会同时建立多条 TLS 连接，单个慢握手不得阻塞后面窗格。
        request.settimeout(10)
        tls_socket = self.tls.wrap_socket(request, server_side=True, do_handshake_on_connect=False)
        super().process_request_thread(tls_socket, client_address)


class Fixture(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, body, mime):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path == "/play":
            self.reply(game_page().encode(), "text/html")
        elif parsed.path == "/assets/common.bin":
            self.reply(SHARED, "application/octet-stream")
        elif parsed.path.startswith("/assets/private/"):
            self.reply(Path(parsed.path).stem.encode() + bytes([0]) + SHARED, "application/octet-stream")
        elif parsed.path == "/room":
            player = parse_qs(parsed.query)["player"][0]
            key = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
            self.send_response(101)
            self.send_header("Connection", "Upgrade")
            self.send_header("Upgrade", "websocket")
            self.send_header("Sec-WebSocket-Accept", base64.b64encode(hashlib.sha1(key.encode()).digest()).decode())
            self.end_headers()
            marker = ("received-" + player).encode()
            self.wfile.write(bytes([0x81, len(marker)]) + marker)
            self.wfile.flush()
            self.connection.settimeout(3)
            self.rfile.read(2)
            self.close_connection = True
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path == "/game-api/test/info":
            self.reply(b"response-" + self.rfile.read(int(self.headers["Content-Length"])), "text/plain")
        else:
            self.send_error(404)


def game_page():
    return """<!doctype html><link rel="icon" href="data:,"><body><output id="complete"></output><script>
    const player = new URL(location.href).searchParams.get("player");
    const resources = [
      fetch('/assets/common.bin').then(r=>r.arrayBuffer()),
      fetch('/assets/private/'+player+'.bin').then(r=>r.arrayBuffer()),
      fetch('/game-api/test/info',{method:'POST',body:player}).then(r=>r.text()),
      new Promise(resolve => {
        const ws=new WebSocket('wss://'+location.host+'/room?player='+player);
        ws.onopen=()=>ws.send('sent-'+player);
        ws.onmessage=e=>{if(e.data==='received-'+player) resolve();};
      })
    ];
    Promise.all(resources).then(()=>document.querySelector('#complete').textContent=player);
    </script></body>"""


def content_bytes(content):
    if "text" not in content:
        return None
    text = content["text"]
    if content.get("encoding") == "base64" or content.get("_encoding") == "base64":
        return base64.b64decode(text, validate=True)
    return text.encode()


def verify_player(archive, rows, entries, ws, player, extensions):
    def request_file(row):
        if digest := row.get("fp_request_body_sha256"):
            return "bodies/" + digest + extensions.get(digest, ".bin")
        return row.get("request_body")

    def normalized(data):
        return hashlib.sha256(data.replace(player.encode(), b"{player}")).hexdigest() if data is not None else None

    def path(url):
        return urlsplit(url).path.replace(player, "{player}")

    private = "/assets/private/" + player + ".bin"
    expected = {"/assets/common.bin": SHARED, private: player.encode()+b"\0"+SHARED,
                "/game-api/test/info": ("response-"+player).encode()}
    by_path = {urlsplit(row["url"]).path: row for row in rows}
    assert {p for p in by_path if p.startswith("/assets/private/")} == {private}, by_path.keys()
    for p, body in expected.items():
        assert archive.read(by_path[p]["body"]) == body, p
    assert archive.read(request_file(by_path["/game-api/test/info"])) == player.encode()
    evidence_rows = sorted((r["method"], path(r["url"]), r["status"],
                            normalized(archive.read(request_file(r))) if request_file(r) else None,
                            normalized(archive.read(r["body"])) if r.get("body") else None) for r in rows)
    har_rows = []
    for entry in entries:
        req, res = entry["request"], entry["response"]
        p = urlsplit(req["url"]).path
        assert not p.startswith("/api/windows"), p
        body = content_bytes(res["content"])
        post = content_bytes(req.get("postData", {}))
        if p in expected:
            assert body == expected[p], p
        if p == "/game-api/test/info":
            assert post == player.encode()
        har_rows.append((req["method"], path(req["url"]), res["status"], normalized(post), normalized(body)))
    assert {p for _,p,*_ in har_rows} == {path(r["url"]) for r in rows}
    messages = sorted((row["direction"], row["data"]) for row in ws)
    assert messages == [("received","received-"+player), ("sent","sent-"+player)], messages
    return evidence_rows, sorted(har_rows), [(d, v.replace(player, "{player}")) for d, v in messages]


def archive_events(archive):
    entries = json.loads(archive.read("network.har"))["log"]["entries"]
    return entries, [json.loads(line) for line in archive.read("websockets.jsonl").splitlines()]


def verify_game_zip(data, sources, data_dir):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["state"] == "completed" and manifest["target_game"]["site"] == "tes-108"
        meta = manifest["fp_archive"]
        assert len(meta["session_ids"]) == len(sources) and set(meta["session_ids"]) == set(sources)
        entries, events = archive_events(archive)
        rows = manifest["rows"]
        assert {r["fp_batch_id"] for r in rows} == set(sources)
        assert len({r["id"] for r in rows}) == len(rows)
        assert {e["fp_batch_id"] for e in entries} == {w["fp_batch_id"] for w in events} == set(sources)
        assert len(archive.namelist()) == len(set(archive.namelist()))
        source_signatures, shared_files = [], set()
        for sid, (window_id, player, original_rows) in sources.items():
            assert meta["sessions"][sid]["fp_window_id"] == window_id
            own_rows = [r for r in rows if r["fp_batch_id"] == sid]
            assert len(own_rows) == len(original_rows)
            assert {r["fp_row_id"]:(r["method"],r["url"]) for r in own_rows} == original_rows
            own_entries = [e for e in entries if e["fp_batch_id"] == sid]
            own_events = [w for w in events if w["fp_batch_id"] == sid]
            assert {e["fp_row_id"]:(e["request"]["method"],e["request"]["url"]) for e in own_entries} == original_rows
            assert len(own_entries) == len(original_rows)
            assert all(e["fp_window_id"] == window_id for e in own_entries + own_events)
            source_signatures.append(verify_player(archive, own_rows, own_entries, own_events, player, meta.get("object_extensions", {})))
            shared_files.update(r["body"] for r in own_rows if urlsplit(r["url"]).path == "/assets/common.bin")
        assert len(shared_files) == 1
        objects = [n for n in archive.namelist() if n.startswith("bodies/") and not n.endswith("/")]
        hashes = [hashlib.sha256(archive.read(n)).digest() for n in objects]
        assert len(hashes) == len(set(hashes)) == meta["file_count"]
        assert hashes.count(hashlib.sha256(SHARED).digest()) == 1
        files = list(data_dir.rglob("manifest.json"))
        assert len(files) == 1 and json.loads(files[0].read_text(encoding="utf-8")) == manifest
        disk_bodies = [p for p in (files[0].parent/"bodies").iterdir() if p.is_file()]
        assert sorted(hashlib.sha256(p.read_bytes()).digest() for p in disk_bodies) == sorted(hashes)
        assert not [p for p in data_dir.rglob("*") if p.is_dir() and p.name in sources]
        return source_signatures, len(files)


async def scenario(browser, ui, ws_port, count, legacy=False):
    with tempfile.TemporaryDirectory(prefix="fp-parity-") as temp, patch.object(app,"DATA",Path(temp)), patch.object(app,"SESSIONS",{}):
        if app.DATA.resolve()!=Path(temp).resolve() or (not legacy and app.DATA.resolve()==DEFAULT_FP_ROOT.resolve()):
            raise RuntimeError('对照测试只能写入已分配的临时根目录。')
        context = await browser.new_context(service_workers="block", ignore_https_errors=True)
        page = await context.new_page()
        diagnostics = []
        page.on("pageerror", lambda error: diagnostics.append(str(error)))
        page.on("console", lambda message: diagnostics.append(message.text) if message.type == "error" else None)
        async def route_request(route):
            request = route.request
            u = urlsplit(request.url)
            if (u.netloc == urlsplit(ui).netloc and u.scheme == "http") or (
                    u.netloc == f"127.0.0.1:{ws_port}" and u.scheme == "https"):
                await route.continue_()
            elif u.netloc == "game.qa.invalid" and u.scheme == "https" and u.path == "/play":
                await route.fulfill(status=302,headers={"Location":f"https://127.0.0.1:{ws_port}/play?{u.query}"})
            else:
                await route.abort("blockedbyclient")
        await context.route("**/*",route_request)
        if legacy:
            # 原单窗链路使用 Capture.watch_context 订阅原生事件，并实际生成历史 HAR 和清单。
            player = "tesbaseline"
            url = GAME + "/play?player=" + player
            capture = app.Capture(url, manual_login=True)
            app.SESSIONS[capture.id] = capture
            capture.watch_context(context)
            legacy_page = await context.new_page()
            try:
                await legacy_page.goto(url)
                await legacy_page.locator("#complete:not(:empty)").wait_for(timeout=10000)
                for _ in range(50):
                    if capture.ws_count >= 2 and not capture.tasks:
                        break
                    await asyncio.sleep(0.05)
                capture.accepting = False
                if capture.tasks:
                    await asyncio.gather(*tuple(capture.tasks))
                write_page_har(capture.folder,capture.rows,capture.created)
                capture.save_manifest()
                data = io.BytesIO()
                with zipfile.ZipFile(data,'w') as zipfile_out:
                    for file in capture.folder.rglob('*'):
                        if file.is_file(): zipfile_out.write(file,file.relative_to(capture.folder))
                with zipfile.ZipFile(data) as archive:
                    manifest = json.loads(archive.read("manifest.json"))
                    assert manifest["state"] == "completed" and "fp_archive" not in manifest
                    entries, events = archive_events(archive)
                    return [verify_player(archive, manifest["rows"], entries, events, player, {})]
            finally:
                await context.close()
        bridge = await attach_workspace(page,ui)
        try:
            await page.goto(ui)
            await page.locator("#game").select_option("tes-108")
            await enqueue_batch(page,'tes-108',count)
            cards = page.locator("article.game-window")
            sources = {}
            for i in range(count):
                card = cards.nth(i)
                output = card.frame_locator("iframe").locator("#complete:not(:empty)")
                try:
                    player = await output.inner_text(timeout=10000)
                except Exception as error:
                    raise AssertionError(f"测试窗 {i} 尚未同时取得 HTTP 和 WS 结果：{diagnostics}") from error
                window_id = await card.get_attribute("data-window-id")
                cap = bridge.windows[window_id]
                original = {r["id"]:(r["method"],r["url"]) for r in cap.rows}
                sources[cap.id] = (window_id, player, original)
            assert len({s[1] for s in sources.values()}) == count
            if count > 1:
                sid = next(iter(sources))
                card = page.locator('article[data-window-id="'+sources[sid][0]+'"]')
                await card.locator('.window-close').click()
                await card.wait_for(state='detached')
                active = [c.snapshot(include_rows=False) for c in bridge.windows.values()]
                listed = game_rows(Path(temp),active)
                assert len(listed) == 1 and listed[0]["downloadable"]
                assert {w["id"] for w in listed[0]["windows"]} == set(sources) - {sid}
                partial = io.BytesIO()
                write_archive_zip(published_directory(Path(temp),'tes-108'),partial,include_har=True)
                with zipfile.ZipFile(partial) as archive:
                    assert json.loads(archive.read("manifest.json"))["fp_archive"]["session_ids"] == [sid]
            # 正常逐窗关闭，使下一轮同款测试可以由新的队列项认领。
            for window_id,_,_ in sources.values():
                card = page.locator('article[data-window-id="'+window_id+'"]')
                if await card.count():
                    await card.locator('.window-close').click()
                    await card.wait_for(state='detached')
        finally:
            await bridge.close()
        try:
            games = game_rows(Path(temp))
            assert len(games) == 1 and games[0]["game_id"] == "tes-108"
            assert games[0]["windows"] == [] and games[0]["session_count"] == count and games[0]["downloadable"]
            archive = io.BytesIO()
            write_archive_zip(published_directory(Path(temp),'tes-108'),archive,include_har=True)
            return verify_game_zip(archive.getvalue(), sources, Path(temp))
        finally:
            await context.close()


async def main(ui, cert_dir):
    openssl = shutil.which("openssl")
    if not openssl:
        git_bin = shutil.which("git")
        candidate = Path(git_bin).resolve().parents[1] / "usr" / "bin" / "openssl.exe" if git_bin else None
        if not candidate or not candidate.is_file():
            raise RuntimeError("本机测试 HTTPS/WSS 夹具需要 OpenSSL，可使用 Git for Windows 随附版本。")
        openssl = str(candidate)
    cert, key = Path(cert_dir)/"test.crt", Path(cert_dir)/"test.key"
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    game = FixtureServer(("127.0.0.1", 0), Fixture)
    game.tls = tls
    game_thread = threading.Thread(target=game.serve_forever, daemon=True)
    game_thread.start()
    try:
        async with async_playwright() as playwright:
            browser = await launch_browser(playwright, headless=True)
            try:
                args = (browser,ui,game.server_port)
                reference = await asyncio.create_subprocess_exec(sys.executable,__file__,'--legacy',ui,str(game.server_port),
                                                                 stdout=asyncio.subprocess.PIPE)
                raw,_ = await reference.communicate()
                assert reference.returncode==0, '未能生成历史单窗基线'
                legacy = json.loads(raw)
                solo, solo_archives = await scenario(*args,1)
                many, many_archives = await scenario(*args,10)
                assert legacy == json.loads(json.dumps(solo)) and many == solo * 10, (legacy,solo,many)
                print(json.dumps({"legacyRows":len(legacy[0][0]), "managedArchives":solo_archives+many_archives,
                                  "sourceWindows":len(solo)+len(many), "simultaneousWindows":len(many)}))
            finally:
                await browser.close()
    finally:
        game.shutdown()
        game.server_close()
        game_thread.join()


async def reference_run(ui, port):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            print(json.dumps(await scenario(browser,ui,port,1,legacy=True)))
        finally:
            await browser.close()


if __name__ == "__main__":
    if sys.argv[1]=='--legacy':
        asyncio.run(reference_run(sys.argv[2],int(sys.argv[3])))
    else:
        with tempfile.TemporaryDirectory(prefix="fp-local-https-") as cert_dir:
            asyncio.run(main(sys.argv[1], cert_dir))
