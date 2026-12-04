"""将已核验的 PG JSON 采集结果写成平台原生前端和 TypeScript 协议源码。"""
import hashlib
import json
import re
import shutil
from collections import Counter
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from offline_samples import HISTORY, OPERATOR_SESSION, PROXY, PUBLIC, RESUME_SESSION, SUMMARY, WALLETS
from image_browser import _domain_parameter
from menu_resources import localize_document, localize_html
from static_client import RESERVED, jpeg_target
from shared_shell import same_version_assets
import history_support

TEMPLATES = Path(__file__).resolve().parent / "typescript" / "frontend"
SHA = re.compile(r"[0-9a-f]{64}")
MIMES = {
    ".js": {"application/javascript", "text/javascript"}, ".json": {"application/json"},
    ".html": {"text/html"}, ".css": {"text/css"}, ".png": {"image/png"},
    ".mp3": {"audio/mpeg", "audio/mp3"}, ".ogg": {"audio/ogg"}, ".wav": {"audio/wav"},
    ".woff": {"font/woff", "application/font-woff"}, ".woff2": {"font/woff2"},
    ".ttf": {"font/ttf"}, ".wasm": {"application/wasm"}, ".bin": {"application/octet-stream"},
    ".plist": {"application/octet-stream", "application/xml", "text/xml"},
}
SAFE_ROOTS = {"shared", "loader", "favicon"}


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _protocol(code, entry, bundle):
    match = re.fullmatch(r"/([0-9]{1,9})/index\.html", entry)
    slug = bundle.get("bootstrap_game", "")
    if not match or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,54}", slug):
        raise ValueError("找不到对应的原版数字入口或游戏协议标识")
    gid = match[1]
    version = bundle.get("bootstrap_version")
    binary = bundle.get("pg_binary") or {}
    transport = binary.get("transport")
    if not ((version == "v2" and not binary) or (version == "v4" and binary.get("gid") == int(gid)
            and binary.get("types") and transport in ("packed", "form-protobuf"))):
        raise ValueError("原生协议需要本版已核对的游戏编号、编码和回包声明")
    prefix = "/game-api/" + slug + "/" + version + "/"
    spin, info_path = prefix + "Spin", prefix + "GameInfo/Get"
    spins = bundle.get("spin_paths", [])
    if len(spins) != 1 or spins[0] not in (spin, prefix + "spin") or set(bundle["game_info"]) != {info_path}:
        raise ValueError("启动和回合响应的游戏标识或协议版本不匹配")
    fixed = bundle["fixed"]
    auth = {k: v for k, v in fixed[OPERATOR_SESSION].items() if k not in {"tk", "pid", "pcd", "nkn", "ioph", "eatk", "cc"}}
    if str(auth["gm"][0]["gid"]) != gid:
        raise ValueError("入口编号和原版验证会话归属不一致")
    # 原站公布的赔率不属于本地引擎的数学模型。原版菜单资料仍由已抓取 GameRule 提供。
    auth["gm"] = [{k: v for k, v in game.items() if k != "rtp"} for game in auth["gm"]]
    auth.update(ioph="local", eatk="")
    return {"code": code, "gid": gid, "slug": slug, "entry": entry,
            **({"binarySchema": binary["types"], "binaryTransport":transport} if binary else {}),
            "auth": auth, "authPaths": [OPERATOR_SESSION, RESUME_SESSION],
            **({"selectionPath":spin+"/Free/PlayerSelection"} if (gid,slug,version)==("67","shaolin-soccer","v4") else {}),
            "infoPath": info_path, "spinPath": spins[0], "info": bundle["game_info"][info_path],
            "publicGet": bundle.get("public_get", {}), "history": bundle.get("history", {}),
            "fixed": {k: v for k, v in fixed.items() if k.removeprefix(PROXY) in PUBLIC and k.startswith(PROXY)}}


def _safe_path(path, gid):
    if not isinstance(path, str) or not path.startswith("/") or re.search(r'[%?#\\\x00-\x1f<>:"|*]', path):
        raise ValueError("公开资源路径存在无效字符")
    parts = path[1:].split("/")
    if parts[0] not in SAFE_ROOTS | {gid} or any(not p or p in (".", "..") or p.endswith((".", " ")) or RESERVED.match(p) for p in parts):
        raise ValueError("公开资源路径超出游戏客户端范围")
    return "/".join(parts)


def _source(root, item):
    rel, digest = item["file"], item["sha256"]
    match = re.fullmatch(r"(?:client|frontend)/objects/([a-f0-9]{64})(\.[a-z0-9]+)?", rel)
    if not match or match[1] != digest or not SHA.fullmatch(item["source_sha256"]):
        raise ValueError("原文件哈希索引无效")
    file = (root / rel).resolve(strict=True)
    if not file.is_relative_to(root) or not file.is_file() or file.stat().st_size > 128 * 1024 * 1024:
        raise ValueError("原文件不在指定的转换暂存区中")
    data = file.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("抓取的资源对象校验失败")
    return data


def _output_path(item, gid, shared_path):
    path = item["path"]
    suffix = {"image/png":".png","text/css":".css","application/json":".json"}.get(item["mime"])
    if suffix and (shared_path or path.split("/")[1] not in SAFE_ROOTS | {gid}):
        source = item["origin"] + path
        return gid + "/captured-menu/" + hashlib.sha256(source.encode("utf-8")).hexdigest() + suffix
    return _safe_path(path, gid)


def emit_native_frontend(staging_root, project_root, code, manifest, bundle, *, duel=False):
    root, output = Path(staging_root).resolve(), Path(project_root)
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", code):
        raise ValueError("平台游戏代码无效")
    target, backend = output / "frontend", output / "backend"
    protocol = _protocol(code, manifest["entry"]["path"], bundle)
    if duel:
        prefix=protocol['infoPath'].removesuffix('GameInfo/Get')
        protocol.update(selectionPath=prefix+'Gesture/Select',updatePath=prefix+'GameInfo/Update')
    assets = [*manifest["assets"], *same_version_assets(root, manifest["assets"])]
    counts = Counter(v["path"].casefold() for v in assets)
    paths = [_output_path(v, protocol["gid"], counts[v["path"].casefold()] > 1) for v in assets]
    reserved = {p.casefold() for p in paths}
    if len(reserved) != len(paths):
        raise ValueError("多个采集资源映射到同一本机路径，请核对来源和大小写冲突")
    aliases, resources, images, routes = {}, [], [], {}
    by_path = {}
    for item, path in zip(assets, paths):
        local = "/" + (jpeg_target(path, reserved) if item["mime"] == "image/png" and PurePosixPath(path).suffix.lower() != ".png" else path)
        routes[item["origin"] + item["path"]] = local
        by_path.setdefault(item["path"], set()).add(local)
    for original, targets in by_path.items():
        if len(targets) == 1 and original not in targets:
            aliases[original] = next(iter(targets))
    known = set(routes.values()) | set(aliases)
    if protocol["entry"] not in known:
        raise ValueError("没有抓取到原版启动 HTML")
    for item, path in zip(assets, paths):
        origin = urlsplit(item["origin"])
        if origin.scheme not in ("http", "https") or not origin.hostname or origin.username or origin.password or origin.path or origin.query or origin.fragment:
            raise ValueError("公开资源索引包含不明确的来源")
        source_path = item["path"]
        source_url = item["origin"] + source_path
        relative = routes[source_url][1:]
        suffix = PurePosixPath(relative).suffix.lower()
        mime = item["mime"].split(";")[0].strip().lower()
        if mime not in MIMES.get(suffix, set()):
            raise ValueError("原生客户端需要适配资源类型 " + suffix + " " + mime)
        raw = _source(root, item)
        if suffix == ".plist":
            import plistlib
            try:
                if not isinstance(plistlib.loads(raw), dict):
                    raise ValueError
            except Exception:
                raise ValueError("原版 plist 配置结构无法核对 " + relative) from None
        if suffix == ".png":
            if raw[:8] != b"\x89PNG\r\n\x1a\n" or len(raw) < 33 or raw[12:16] != b"IHDR" or raw[28] != 1:
                raise ValueError("图片未通过 Adam7 PNG 校验 " + relative)
            images.append({"source_path": source_path, "path": relative, "interlace_method": 1,
                           "before_bytes": item["source_bytes"], "after_bytes": len(raw), **item.get("pixels", {})})
        elif source_path == protocol["entry"]:
            if item["origin"] != manifest["entry"]["origin"]:
                raise ValueError("HTML 来源与选定入口不匹配")
            # 在首个原版脚本运行前安装地址和会话适配。未提供的浏览器标签图标不改用游戏内素材。
            html = localize_html(raw.decode("utf-8"), source_url, routes)
            html = re.sub(r'<link\b[^>]*\bhref="(/favicon/[^"]+)"[^>]*>', lambda m: m[0] if m[1] in known else "", html, flags=re.I)
            policy = ("default-src 'none'; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; "
                      "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; "
                      "media-src 'self' data: blob:; connect-src 'self' blob:; worker-src 'none'; "
                      "frame-src 'self'; object-src 'none'; form-action 'none'; base-uri 'self'")
            tags = ('<meta name="referrer" content="no-referrer"><meta http-equiv="Content-Security-Policy" content="'
                    + policy + '"><script src="/local-bootstrap.js"></script><script src="/local-frame-clock.js"></script>')
            html, replaced = re.subn(r"<head\b[^>]*>", lambda m: m[0] + tags, html, count=1, flags=re.I)
            if not replaced:
                raise ValueError("原版 HTML 缺少可定位的启动头部")
            raw = html.encode("utf-8")
        elif suffix in (".css", ".json"):
            raw = localize_document(raw, suffix, source_url, routes)
        _write(target / relative, raw)
        resources.append({"path": relative, "source": item["origin"] + source_path, "source_sha256": item["source_sha256"],
                          "source_size": item["source_bytes"], "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                          **({"shared_index_sha256":item["shared_index_sha256"]} if item.get("shared_index_sha256") else {})})
    protocol["localUnit"] = 100  # 与生成的本地引擎描述一致，商户钱包精度单独处理。
    assets_audit = history_support.supplement(target, resources, routes, known, images)
    history_profile = history_support.profile(protocol, assets_audit)
    _write(output / "instance/history-profile.json", _json(history_profile))
    protocol["roots"] = sorted({path.split("/")[0] for path in paths})
    _write(target / "fixtures/resource-index.json", _json({"game": code, "entry": protocol["entry"][1:], "resources": resources}))
    _write(target / "fixtures/image-map.json", _json(aliases))
    _write(target / "fixtures/image-conversion-report.json", _json({"images": images}))
    api_paths = set(protocol["authPaths"]) | set(protocol["fixed"]) | set(protocol["publicGet"]) | WALLETS | {HISTORY, SUMMARY, PROXY+"v2/GameRule/Get", protocol["infoPath"], protocol["spinPath"]}
    api_paths.update({PROXY+"ServerManager/RefreshWallet", PROXY+"v2/Resources/GetByResourcesTypeIds"})
    if protocol.get("selectionPath"):
        api_paths.add(protocol["selectionPath"])
    if protocol.get("updatePath"):
        api_paths.add(protocol["updatePath"])
    bootstrap = (TEMPLATES / "local-bootstrap.js").read_text("utf-8")
    origin = bundle.get("bootstrap_origin")
    if origin not in bundle["origin_routes"] or "POST " + protocol["spinPath"] not in bundle["origin_routes"][origin]:
        raise ValueError("API 启动域和回合样本来源不匹配")
    for marker, data in (("__ASSET_PATHS__", dict.fromkeys(sorted(known), 1)), ("__SOURCE_ROUTES__", routes), ("__IMAGE_MAP__", aliases), ("__API_PATHS__", dict.fromkeys(sorted(api_paths), 1)), ("__API_DOMAIN__", _domain_parameter(origin))):
        bootstrap = bootstrap.replace(marker, _json(data))
    _write(target / "local-bootstrap.js", history_support.local_client() + bootstrap)
    shutil.copyfile(TEMPLATES / "local-frame-clock.js", target / "local-frame-clock.js")
    # 配置为脱敏后的启动字段；回合响应由独立计算服务和平台钱包实时生成。
    _write(backend / "fixtures/client-protocol.ts", "export const clientProtocol: Record<string, any> = " + json.dumps(protocol, ensure_ascii=False, indent=2, allow_nan=False) + ";\n")
    module = code.replace("-", "_")
    if protocol.get("binarySchema"):
        shutil.copyfile(TEMPLATES / "pg-v4.ts", backend / "fixtures/pg-v4.ts")
    packed = protocol.get("binaryTransport") == "packed"
    if packed:
        shutil.copyfile(TEMPLATES / "pg-packed.ts", backend / "fixtures/pg-packed.ts")
    for name, dest in (("demo.ts", f"services/{module}_demo.ts"), ("adapter.ts", f"adapters/{module}.ts")):
        generated = (TEMPLATES / name).read_text("utf-8").replace("__GAME_MODULE__", module)
        if name == "adapter.ts":
            generated = history_support.adapter(generated)
        if protocol.get("binarySchema") and name == "demo.ts":
            if packed:
                generated = ('import { localGameInput, packLocal } from "../fixtures/pg-packed.js";\n' + generated).replace(
                    '    const data = self.server.pg.handle(path, body,',
                    '    const binary = path === source.infoPath || path === source.spinPath || path === source.selectionPath;\n'
                    '    const input = binary ? localGameInput(body,source.gid,path === source.infoPath,path === source.selectionPath) : null;\n'
                    '    const data = self.server.pg.handle(path, input?.body ?? body,')
            pack_reply = ('      const bytes = packLocal(encoded,input!.seed,source.gid);\n' if packed
                          else '      const bytes = encoded;\n')
            generated = ('import { encodeV4Reply } from "../fixtures/pg-v4.js";\n' + generated).replace(
                '    return method(self, "_json", 200, p.from(data));',
                '    if (path === source.infoPath || path === source.spinPath || path === source.selectionPath) {\n'
                '      const encoded = encodeV4Reply(data.dt, source.binarySchema, path === source.infoPath);\n' + pack_reply +
                '      method(self, "send_response", 200); method(self, "send_header", "Content-Type", "application/octet-stream");\n'
                '      method(self, "send_header", "Content-Length", String(bytes.length)); method(self, "end_headers");\n'
                '      return method(self.wfile, "write", bytes);\n    }\n    return method(self, "_json", 200, p.from(data));')
        _write(backend / dest, generated)
    original = next(row for row in resources if "/" + row["path"] == protocol["entry"])
    history = protocol["history"]
    notes = [
        "# 原版前端与协议", "",
        f"原始入口为 `{original['source']}`。抓取正文 SHA-256 为 `{original['source_sha256']}`，导出后为 `{original['sha256']}`。", "",
        f"共导出 {len(resources)} 项原版资源。每个文件的两个摘要和字节数见 `frontend/fixtures/resource-index.json`。", "",
        "入口在原版脚本之前加载地址与会话适配，沿用项目的帧计时兼容代码。入口添加同源资源策略，移除了没有抓到文件的浏览器标签图标引用。", "",
        f"{len(images)} 个图片文件已逐个检查 PNG 的 Adam7 标记。{len(aliases)} 个旧扩展名映射见 `frontend/fixtures/image-map.json`。CSS 中已抓到的资源引用解析到本地路径。脚本动态生成的画面继续由原版渲染。", "",
        f"启动参数 ao 来自本批次的公开 API 域。浏览器将已登记资源与协议请求送至当前游戏来源。试玩首次验证使用平台本次签发的会话，`{protocol['spinPath']}` 使用计算服务结算，再由玩家账本填写余额与流水编号。", "",
        "## 历史记录与规则", "",
        f"同版已核对的历史记录样本中，空查询 {history.get('empty_history_checks', 0)} 次，有记录查询 {history.get('history_checks', 0)} 次。汇总的空查询 {history.get('empty_summary_checks', 0)} 次，有记录查询 {history.get('summary_checks', 0)} 次。", "",
    ]
    if not history.get("history_checks") or not history.get("summary_checks"):
        notes += ["请使用已有记录打开原版 History，选择覆盖该局的日期，并打开单局详情。出现连续状态时，保留从首步到结算的所有回包，同时抓取汇总响应。本地查询按实际持久化游戏局计算。缺少同版样本时，原版兼容性仍待验证。", ""]
    notes += ["原版规则菜单里的 RTP 来自抓取时的规则说明。关于本地引擎的符号权重、结算校验与覆盖范围，请查看实例规则及逐局验收记录。", ""]
    _write(output / "docs/原版前端与协议.md", "\n".join(notes))
    protocol_name = {"packed":"PG v4 二进制/Protobuf", "form-protobuf":"PG v4 表单/Protobuf"}.get(protocol.get("binaryTransport"), "PG JSON v2")
    return {"entry": protocol["entry"], "protocol": protocol_name, "protocol_slug": protocol["slug"], "resource_count": len(resources),
            "png_count": len(images), "aliased_images": len(aliases), "history_evidence": protocol["history"], "history_profile": history_profile}
