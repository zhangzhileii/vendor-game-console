"""从未登记游戏的录制中恢复可追溯的原始客户端文件。所有输入均来自本地抓取。"""
from collections import Counter, defaultdict
import hashlib
from html.parser import HTMLParser
import io
import json
from pathlib import Path, PurePosixPath
import re
from urllib.parse import parse_qsl, urljoin, urlsplit

from jpeg_interlace import convert_jpeg
from menu_resources import CSS_URL, SRCSET_URL, references, url_value
from png_interlace import convert_png
from static_client import address
from ways_engine import CaptureGap


SCRIPTS = {".js", ".mjs", ".cjs"}
PICTURES = {".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif", ".bmp", ".ico", ".svg"}
ASSETS = SCRIPTS | PICTURES | {
    ".css", ".json", ".wasm", ".bin", ".bytes", ".plist", ".atlas", ".fnt", ".txt",
    ".mp3", ".ogg", ".wav", ".m4a", ".mp4", ".webm", ".woff", ".woff2", ".ttf", ".otf",
}
URL_SECRET = re.compile(r"^(?:ot|ops|token|access_token|refresh_token|session(?:_?id|_?token)?|sid|api_?key|mgckey|auth|ticket|signature|password|account_?id|user_?id|player_?id)$", re.I)
SENSITIVE_VALUE = re.compile(rb"""(?i)(?:-----BEGIN [A-Z ]*PRIVATE KEY-----|\beyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]{8,}|["'](?:password|passwd|api[_-]?key|session[_-]?token|access[_-]?token|refresh[_-]?token|private[_-]?key|client[_-]?secret|e-?mail|phone(?:Number)?|account[_-]?id|player[_-]?id|user[_-]?id)["']\s*:\s*["'][^"'\s]{3,}["'])""")
GAME_ROOT = re.compile(r"^(?:game[-_ ]?(?:canvas|container|root|view)|unity[-_ ]?(?:canvas|container)|cocos[-_ ]?container|game_div|playfield)$", re.I)
ENGINE = re.compile(rb"""(?:\.getContext\s*\(\s*["'](?:webgl2?|2d|experimental-webgl)["']|\bcreateUnityInstance\s*\(|\bnew\s+Phaser\.Game\s*\()""")
INLINE_SVG = re.compile(rb"""<svg(?:\s|>)|data:image/svg\+xml""", re.I)
PRIVATE_ROUTE = re.compile(r"/(?:api|graphql|auth|login|logout|profile|account|wallet|player|payment|session|oauth|telemetry|analytics|users?)(?:/|$)", re.I)
PERSONAL_JSON_KEYS = {
    "sessionid", "sessiontoken", "playerid", "playername", "userid", "username",
    "accountid", "accountnumber", "email", "phonenumber", "fullname", "clientsecret",
    "accesstoken", "refreshtoken", "authtoken", "password", "privatekey", "streetaddress",
}
MAX_FILE, MAX_TOTAL, MAX_FILES = 32 << 20, 384 << 20, 8000


def _key(raw):
    try:
        return address(raw)
    except (ValueError, TypeError, UnicodeError):
        return None


def _url(key):
    return key[0] + key[1]


def _origin(path):
    return {"origin": path[0], "path": path[1]}


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def query_secrets(url):
    return {value.encode() for name, value in parse_qsl(urlsplit(url).query, keep_blank_values=True)
            if URL_SECRET.fullmatch(name) and 8 <= len(value) <= 8192}


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canvas = self.root = self.form = self.script = False
        self.frames, self.refs, self.scripts, self.required = [], [], [], []
        self.in_script = self.in_style = False
        self.code = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "style":
            self.in_style = True
        if a.get("style"):
            self.refs.extend(url_value(m) for m in CSS_URL.finditer(a["style"]))
        if tag in ("img", "source", "link"):
            for attr in ("srcset", "imagesrcset"):
                self.refs.extend(m[2] for m in SRCSET_URL.finditer(a.get(attr) or "") if not re.fullmatch(r'[\d.]+[wx]',m[2]))
        self.canvas |= tag == "canvas"
        self.root |= bool(GAME_ROOT.fullmatch(a.get("id") or ""))
        self.form |= tag == "input" and (a.get("type") or "").lower() == "password"
        if tag == "iframe" and a.get("src"):
            self.frames.append(a["src"])
        if tag == "script":
            self.in_script = self.script = True
            if a.get("src"):
                self.scripts.append(a["src"])
                self.required.append(a["src"])
        if tag == "link" and "stylesheet" in (a.get("rel") or "").lower().split() and a.get("href"):
            self.required.append(a["href"])
        if tag in {"script", "link", "img", "source", "audio", "video", "style"}:
            for attr in ("href", "src", "poster"):
                if a.get(attr):
                    self.refs.append(a[attr])

    def handle_data(self, data):
        if self.in_script:
            self.code.append(data)
        elif self.in_style:
            self.refs.extend(url_value(m) for m in CSS_URL.finditer(data))

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = False
        elif tag == "style":
            self.in_style = False


def _public_body(group):
    """同一路径剥除查询后只接受唯一内容，避免把会话或版本变体配错。"""
    raw = None
    for item in group:
        if not item["has_body"]:
            continue
        if (item.get("size") or 0) > MAX_FILE:
            raise ValueError("单项正文超过转换器上限")
        candidate = item["read"]()
        # 同一次浏览器加载有时会留下 HTTP 200 的空图片缓存记录。非空原件仍需全部一致。
        if not candidate and PurePosixPath(urlsplit(item.get("url", "")).path).suffix.lower() in PICTURES:
            continue
        if not candidate:
            raise CaptureGap("缺少非空的成功响应正文")
        if len(candidate) > MAX_FILE:
            raise ValueError("单项正文超过转换器上限")
        if raw is not None and raw != candidate:
            raise CaptureGap("同一公开路径存在不同响应版本，请选择单一版本")
        raw = candidate
    if raw is None:
        raise CaptureGap("缺少已保存的成功响应正文")
    return raw


def _candidates(groups):
    pages, framed = {}, set()
    for key, group in groups.items():
        item = group[0]
        if not (item["mime"].split(";")[0] in ("text/html", "application/xhtml+xml")
                or PurePosixPath(key[1]).suffix.lower() in (".html", ".htm")):
            continue
        if len(pages) > 128:
            raise ValueError("批次中页面过多，请选择单款游戏的批次")
        try:
            raw = _public_body(group)
        except (OSError, ValueError):
            continue
        if len(raw) > 12 << 20:
            continue
        doc = _Page()
        doc.feed(raw.decode("utf-8", errors="replace"))
        pages[key] = doc
        framed.update(_key(urljoin(_url(key), s)) for s in doc.frames)
    found = {}
    for key, doc in pages.items():
        if doc.form or PRIVATE_ROUTE.search(key[1]):
            continue
        evidence = []
        if doc.canvas:
            evidence.append("原始 HTML 包含 canvas")
        if doc.root and doc.script:
            evidence.append("页面包含游戏引擎根节点及脚本")
        if key in framed:
            evidence.append("由抓取中的 iframe 引用")
        if not doc.canvas and not doc.root:
            code_marker = any(ENGINE.search(s.encode()) for s in doc.code)
            for src in doc.scripts:
                dependency = _key(urljoin(_url(key), src))
                if dependency not in groups:
                    continue
                try:
                    if ENGINE.search(_public_body(groups[dependency])):
                        code_marker = True
                        break
                except (OSError, ValueError):
                    pass
            if code_marker:
                evidence.append("原始入口脚本创建游戏渲染上下文")
            elif key not in framed or not doc.script or doc.frames:
                continue
        if evidence:
            found[key] = (doc, evidence)
    return found, pages


def _raster(raw, pixel_evidence=None):
    try:
        from PIL import Image
    except ImportError:
        raise ValueError("图片转换需要 Pillow") from None
    with Image.open(io.BytesIO(raw)) as source:
        if source.format not in {"WEBP", "BMP", "GIF", "AVIF", "ICO"} or getattr(source, "n_frames", 1) != 1:
            raise ValueError("动画、复合图标或未知图像格式需要核对用途")
        if source.format == "ICO" and len(source.ico.sizes()) != 1:
            raise ValueError("图标有多种尺寸，需要指定实际绘制尺寸")
        profile = source.info.get("icc_profile")
        if source.getexif().get(274, 1) != 1 or profile and source.format!="WEBP":
            raise ValueError("图片有颜色或方向元数据，需要核对原版绘制")
        if profile:
            from PIL import ImageCms
            if len(profile)<128 or int.from_bytes(profile[:4],"big")!=len(profile):
                raise ValueError("WebP 的 ICC 配置不完整")
            try:
                parsed = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            except (OSError, ImageCms.PyCMSError):
                raise ValueError("WebP 的 ICC 配置无法解析") from None
            if source.mode not in ("RGB","RGBA") or parsed.profile.xcolor_space.strip()!="RGB":
                raise ValueError("WebP 与 ICC 色彩空间不匹配")
        w, h = source.size
        if w * h > 12_000_000 or max(w, h) > 32768:
            raise ValueError("图像尺寸超过上限")
        pixels = source.convert("RGBA")
        buff = io.BytesIO()
        options = {"icc_profile":profile} if profile else {}
        Image.frombytes("RGBA", (w, h), pixels.tobytes()).save(buff, format="PNG", **options)
        result = convert_png(buff.getvalue())
        with Image.open(io.BytesIO(result)) as checked:
            if result[28] != 1 or checked.size != (w, h) or checked.convert("RGBA").tobytes() != pixels.tobytes():
                raise ValueError("Adam7 像素或尺寸校验失败")
        if profile:
            from jpeg_interlace import verify_browser_pixels
            verify_browser_pixels(raw, result, recover_display=False, source_mime="webp")
            if pixel_evidence is not None:
                pixel_evidence.update(size_px=[w,h], rgba_sha256=hashlib.sha256(pixels.tobytes()).hexdigest(),
                                      source_icc_sha256=hashlib.sha256(profile).hexdigest(),
                                      interlace=1, browser_rgba_equal=True)
        return result


def _materialize(raw, ext, mime, secrets, remarks, pixel_evidence=None):
    if SENSITIVE_VALUE.search(raw) or any(v in raw for v in secrets):
        raise ValueError("正文包含疑似账号信息或抓取时会话值，需脱敏后适配")
    if ext in PICTURES or mime.startswith("image/"):
        if ext == ".svg" or "svg" in mime or INLINE_SVG.search(raw[:2048]):
            raise ValueError("原始矢量素材需按实际绘制尺寸转换并核验")
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            out = convert_png(raw)
        elif raw.startswith(b"\xff\xd8\xff"):
            out, checked = convert_jpeg(raw)
            if pixel_evidence is not None:
                pixel_evidence.update(checked)
        else:
            out = _raster(raw,pixel_evidence)
        return out, ".png", "image/png"
    if ext in SCRIPTS:
        if INLINE_SVG.search(raw):
            remarks.add("原脚本含 SVG 渲染分支，需要核验游戏运行时实际使用的图形")
        if raw.lstrip().startswith((b"<!doctype", b"<html", b"<HTML")):
            raise ValueError("脚本地址返回 HTML")
    elif ext in (".html", ".htm", ".css") or mime == "text/html":
        if INLINE_SVG.search(raw):
            raise ValueError("页面或样式中含内嵌 SVG，需要按实际显示转换")
    if mime in ("text/html", "application/xhtml+xml") and re.search(rb"""<script\b[^>]*\btype=["']importmap["']""", raw, re.I):
        raise ValueError("原入口使用 Import Map，需要兼容性处理")
    if ext == ".json":
        try:
            pending = [json.loads(raw)]
        except (ValueError, RecursionError, UnicodeError):
            raise ValueError("JSON 资源的响应格式不符") from None
        while pending:
            item = pending.pop()
            if isinstance(item, list):
                pending.extend(item)
            elif isinstance(item, dict):
                for key, value in item.items():
                    name = key.lower().replace("_", "").replace("-", "")
                    if name in PERSONAL_JSON_KEYS and value not in ("", None, False):
                        raise ValueError("JSON 中含非空的会话或玩家资料字段，需要核对并脱敏")
                    pending.append(value)
    return raw, ext or ".html", mime


def _scope(chosen, doc, candidates, pages, groups):
    direct = {_key(urljoin(_url(chosen), s)) for s in doc.refs}
    direct.discard(None)
    directory = str(PurePosixPath(chosen[1]).parent).rstrip("/") + "/"
    siblings = {str(PurePosixPath(k[1]).parent).rstrip("/") + "/" for k in candidates if k != chosen}
    single_origin_game = sum(key[0] == chosen[0] for key in candidates) == 1
    referrers = {k: {_key(r.get("referrer", "")) for r in rs if r.get("referrer")} for k, rs in groups.items()}
    allowed = {chosen[0]} | {k[0] for k in direct}
    # 域外 CDN 需要有游戏目录或从原版页面直接引用的静态文件作锚点。
    for k, refs in referrers.items():
        if PurePosixPath(k[1]).suffix.lower() not in ASSETS or PRIVATE_ROUTE.search(k[1]):
            continue
        if chosen in refs or directory != "/" and k[1].startswith(directory) and (
                (chosen[0], "/") in refs and single_origin_game):
            allowed.add(k[0])
    for key, group in groups.items():
        if key == chosen:
            yield key, group
            continue
        if key in pages or PRIVATE_ROUTE.search(key[1]) or PurePosixPath(key[1]).suffix.lower() not in ASSETS:
            continue
        if key in direct:
            yield key, group
            continue
        if key[0] not in allowed or any(key[1].startswith(s) for s in siblings if s != "/" and s != directory):
            continue
        refs = referrers[key]
        origin_only = (chosen[0], "/") in refs and single_origin_game
        if (directory != "/" and key[1].startswith(directory) or chosen in refs or
                origin_only or any(r and r[0] in allowed and r[1].startswith(directory) for r in refs) or
                directory == "/" and key[0] == chosen[0] and len([p for p in pages if p[0]==chosen[0]]) == 1):
            yield key, group


def write_asset(output, key, raw, mime, secrets, remarks, remaining):
    ext = PurePosixPath(key[1]).suffix.lower()
    pixels = {}
    out, suffix, output_mime = _materialize(raw, ext, mime, secrets, remarks, pixels)
    if len(out) > remaining:
        raise ValueError("所选游戏资源总量超出上限")
    digest = _digest(out)
    dest = Path(output) / "client" / "objects" / (digest + suffix)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        dest.write_bytes(out)
    return {**_origin(key), "file": dest.relative_to(output).as_posix(), "mime": output_mime,
            "source_sha256": _digest(raw), "source_bytes": len(raw), "sha256": digest, "output_bytes": len(out),
            **({"pixels": pixels} if pixels else {})}


def private_session_values(rows):
    """从本地会话响应识别需拦截的明文，只在内存中用于检查输出。"""
    from offline_samples import MAX_JSON, OPERATOR_SESSION, RESUME_SESSION
    values = set()
    for row in rows:
        if (row["method"] != "POST" or row["status"] != 200 or not row.get("has_body")
                or not 0 < row["size"] <= MAX_JSON or urlsplit(row["url"]).path not in (OPERATOR_SESSION, RESUME_SESSION)):
            continue
        try:
            payload = json.loads(row["read"]())
        except (ValueError,OSError,UnicodeError):
            continue
        session = payload.get("dt") if isinstance(payload,dict) else None
        if isinstance(session,dict):
            for key in ("tk","eatk","access_token","refresh_token"):
                value = session.get(key)
                if isinstance(value,str) and 8 <= len(value) <= 8192:
                    values.add(value.encode("utf8"))
    return values


def export_captured(rows, output, entry=None, *, private_values=()):
    """只处理有真实引擎入口的客户端；给调用者返回 None 时保留原静态导出的诊断。"""
    groups, failed_assets, secrets, sockets = defaultdict(list), defaultdict(list), set(private_values), set()
    for row in rows:
        key = _key(row["url"])
        if row.get("resource_type", "").lower() == "websocket" or row["url"].startswith(("ws:", "wss:")):
            ws = _key(re.sub("^ws", "http", row["url"]))
            if ws:
                sockets.add(ws)
        if not key or row["method"] != "GET":
            continue
        if row["status"] != 200:
            if 400 <= row["status"] <= 599 and PurePosixPath(key[1]).suffix.lower() in ASSETS:
                failed_assets[key].append(row)
            continue
        secrets.update(query_secrets(row["url"]))
        groups[key].append(row)
    try:
        found, pages = _candidates(groups)
    except ValueError as error:
        return {"status": "needs_adapter", "detail": str(error)}
    entries = sorted(_url(k) for k in found)
    if entry:
        matches = [k for k in found if entry in (_url(k), k[1])]
        if len(matches) != 1:
            return {"status": "choose_entry", "detail": "请选择一个可唯一识别的原版游戏入口", "entries": entries} if found else None
        chosen = matches[0]
    elif len(found) == 1:
        chosen = next(iter(found))
    elif found:
        return {"status": "choose_entry", "detail": "抓取包含多个游戏入口，请选择本次目标", "entries": entries}
    else:
        return None

    doc, entry_evidence = found[chosen]
    required = {_key(urljoin(_url(chosen), value)) for value in doc.required}
    required.discard(None)
    assets, issues, remarks = [], [], set()
    total, entry_ok = 0, False
    # 同路径后续成功取到原件时，以原件为准。错误页只用于诊断，绝不当作游戏资源。
    scoped = {**failed_assets, **groups}
    game_directory = str(PurePosixPath(chosen[1]).parent).rstrip("/") + "/"
    scoped_groups = dict(_scope(chosen, doc, found, pages, scoped))
    # 规则样式、规则 JSON 明确引用的图片可能在独立 CDN，没有页面 Referer。
    # 仅按完整来源和路径在现有归档中取正文，不根据同名文件猜测。
    for key, group in list(scoped_groups.items()):
        if key not in groups or not key[1].endswith(('.css', '.json')):
            continue
        try:
            links = references(key[1], _public_body(group))
        except (ValueError, UnicodeError, OSError, RecursionError):
            continue  # 文件本身仍走下方的完整校验与缺口报告。
        for link in links:
            ref = _key(urljoin(_url(key), link))
            if ref and ref in groups and not PRIVATE_ROUTE.search(ref[1]) and PurePosixPath(ref[1]).suffix.lower() in PICTURES:
                scoped_groups[ref] = groups[ref]
    for key, group in scoped_groups.items():
        if key not in groups:
            if key in required or (game_directory != "/" and key[1].startswith(game_directory)):
                statuses = ", ".join(str(n) for n in sorted({r["status"] for r in group}))
                issues.append({**_origin(key), "kind":"needs_capture", "reason": f"游戏资源返回 HTTP {statuses}，本批未保存该路径的成功正文"})
            continue
        mime = group[0]["mime"].split(";", 1)[0].strip().lower()
        kind = "failed"
        try:
            if total >= MAX_TOTAL or len(assets) >= MAX_FILES:
                raise ValueError("所选游戏资源总量超出上限")
            raw = _public_body(group)
            kind = "needs_adapter"
            asset = write_asset(output, key, raw, mime, secrets, remarks, MAX_TOTAL - total)
            assets.append(asset)
            total += asset["output_bytes"]
            entry_ok |= key == chosen
        except (ValueError, OSError, UnicodeError) as error:
            failure = "needs_capture" if isinstance(error,CaptureGap) else "failed" if isinstance(error,OSError) else kind
            issues.append({**_origin(key), "kind":failure, "reason": str(error)})
    recorded_issues = {(item["origin"], item["path"]) for item in issues}
    for key in sorted(required.difference(groups, recorded_issues)):
        issues.append({**_origin(key), "kind":"needs_capture", "reason": "原版入口引用此脚本或样式，缺少已保存的成功响应"})
    # 原会话参数全部留在采集记录。仅保留能校验取值范围的语言和显示选项。
    launch = {}
    for name, val in parse_qsl(urlsplit(groups[chosen][0]["url"]).query):
        if (name.lower() in {"l", "lang", "locale"} and re.fullmatch(r"[a-zA-Z]{2,3}(?:[-_][a-zA-Z]{2,4})?", val)
                or name == "btt" and re.fullmatch(r"[0-9]{1,2}", val)):
            launch[name] = val
    manifest = {"schema": 1, "entry": _origin(chosen), "launch": launch, "assets": assets}
    if entry_ok:
        (Path(output)/"offline-assets.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    blocked = [f"{x['path']}：{x['reason']}" for x in issues]
    blocked.extend("WebSocket 需要本地事件适配：" + key[1] for key in sorted(sockets) if key[0] == chosen[0])
    return {"status": "captured_candidate" if entry_ok else "needs_adapter",
            "detail": "已按抓取中的游戏入口和资源来源导出，可在隔离浏览器核对加载与交互。" if entry_ok else "原版入口未通过导出检查，请查看缺口。",
            "entry": _origin(chosen), "entry_evidence": entry_evidence, "entries": entries,
            "resource_count": len(assets), "resource_types": dict(Counter(a["mime"] for a in assets)),
            "resource_issues": issues, "blockers": blocked + sorted(remarks)}

