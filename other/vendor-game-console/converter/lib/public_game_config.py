"""从同源、游戏专属并且无状态的公开配置接口恢复可直接返回的 JSON。"""
import json
import re
from collections import defaultdict
from pathlib import PurePosixPath
from urllib.parse import urljoin, urlsplit

MAX_CONFIG_BYTES = 128 * 1024
MAX_DOCUMENT_BYTES = 2 * 1024 * 1024
PUBLIC_ENDPOINT = re.compile(r"/(?:config|configuration|rules|paytable|levels?(?:/[1-9]\d{0,3})?)(?:\.json)?$", re.I)
SEGMENT = re.compile(r"^[a-zA-Z0-9_.-]{1,60}$")
# 这些路径不能用作游戏归属线索，也不接受该目录内的配置接口。
PRIVATE = {"account", "accounts", "auth", "login", "session", "sessions", "wallet", "player", "players",
           "users", "user", "profile", "personal", "private", "me", "my", "history", "billing", "payment"}
SHARED = {"app", "assets", "game", "games", "play", "player", "html", "api", "v1", "client", "static"}
GROUP = {"levels", "level", "grid", "board", "layout", "tiles", "symbols", "paytable", "rules", "config",
         "options", "geometry", "dimensions", "reels", "paylines", "lines", "boardSize", "tileSize"}
NUMBER = {"width", "height", "rows", "cols", "columns", "size", "count", "number", "min", "max", "value",
          "length", "limit", "tileWidth", "tileHeight", "levelCount", "reelCount", "symbolCount"}
ENUM = {
    "difficulty": {"easy", "normal", "medium", "hard", "expert"},
    "direction": {"up", "down", "left", "right", "horizontal", "vertical"},
    "orientation": {"horizontal", "vertical", "portrait", "landscape"},
    "gravity": {"up", "down", "left", "right", "none"},
    "shape": {"square", "rectangle", "circle", "triangle", "hexagon"},
    "mode": {"classic", "standard", "arcade", "puzzle", "fixed", "timed"},
}
PUBLIC_KEYS = GROUP | NUMBER | ENUM.keys()


def _origin(url):
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise ValueError
    parts.port
    return parts.scheme + "://" + parts.netloc.lower()


def _safe_path(path):
    parts = path.strip("/").split("/")
    return (path.startswith("/") and "//" not in path and len(parts) <= 12 and
            all(SEGMENT.fullmatch(p) and p not in {".", ".."} and not (
                set(re.sub(r"([a-z])([A-Z])", r"\1-\2", p).lower().split("-")) & PRIVATE or
                set(re.split(r"[_.-]", p.lower())) & PRIVATE or
                re.search(r"[a-f\d]{16}|\d{10,}", p, re.I)) for p in parts))


def _game_namespace(entry_path):
    base = PurePosixPath(entry_path).parent
    return base if base.name and base.name.casefold() not in SHARED | PRIVATE else None


def _numeric(v):
    return type(v) in (int, float) and 0 <= v <= 1_000_000


def _public_value(key, value, depth=0):
    if depth > 7:
        return False
    if key in ENUM:
        return isinstance(value, str) and value in ENUM[key]
    if key in NUMBER:
        return _numeric(value)
    if key not in GROUP:
        return False
    if isinstance(value, list) and len(value) <= 512:
        return all(_numeric(v) or _public_value(key, v, depth + 1) for v in value)
    if isinstance(value, dict) and 0 < len(value) <= 128:
        return all(_public_value(k, v, depth + 1) if k in PUBLIC_KEYS else (
            key == "paytable" and re.fullmatch(r"\d{1,3}", k) and
            (_numeric(v) or isinstance(v, list) and len(v) <= 128 and all(_numeric(n) for n in v))
        ) for k, v in value.items())
    return False


def _document_references(rows, origin, entry):
    references = set()
    observed = False
    entry_url = origin + entry
    # 只取选定 HTML 中的字面量。账户页面、请求头和无关脚本不参与归属判断。
    quoted = re.compile(r"""["']([^"'\s<>\\]{1,300})["']""")
    for row in rows:
        try:
            if (_origin(row["url"]) != origin or urlsplit(row["url"]).path != entry or
                    row.get("method") != "GET" or row.get("status") != 200 or not row.get("has_body") or
                    row.get("mime", "").split(";")[0].strip() != "text/html" or
                    (row.get("size") or 0) > MAX_DOCUMENT_BYTES):
                continue
            body = row["read"]()
            if not body or len(body) > MAX_DOCUMENT_BYTES:
                continue
            observed = True
            for value in quoted.findall(body.decode("utf-8", errors="replace")):
                if not PUBLIC_ENDPOINT.search("/" + value):
                    continue
                url = urljoin(entry_url, value)
                parsed = urlsplit(url)
                if _origin(url) == origin and not parsed.query and not parsed.fragment and _safe_path(parsed.path):
                    references.add(parsed.path)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return observed, references


def _load_config(row, path):
    if (row.get("method") != "GET" or row.get("status") != 200 or not row.get("has_body") or
            (row.get("size") or 0) > MAX_CONFIG_BYTES or
            row.get("mime", "").lower().split(";")[0].strip() != "application/json"):
        raise ValueError
    raw = row["read"]()
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError
    config = json.loads(raw)
    if isinstance(config, dict) and config and all(k in PUBLIC_KEYS and _public_value(k, v) for k, v in config.items()):
        return config
    if isinstance(config, list) and "/levels" in path.lower() and _public_value("levels", config):
        return config
    raise ValueError


def collect_public_configs(rows, entry_path, entry_origin):
    """返回此入口有证据使用的公共 GET 路由；报告不包含任何 URL 参数或原始响应。"""
    if not entry_origin or not entry_path:
        return {}, {}
    try:
        origin = _origin(entry_origin)
        entry = urlsplit(entry_path).path
    except (ValueError, TypeError):
        return {}, {}
    if not _safe_path(entry):
        return {}, {}
    namespace = _game_namespace(entry)
    observed, refs = _document_references(rows, origin, entry)
    if not observed:
        return {}, {}
    candidates = defaultdict(list)
    for row in rows:
        try:
            if _origin(row["url"]) != origin:
                continue
            url = urlsplit(row["url"])
            if not _safe_path(url.path) or not PUBLIC_ENDPOINT.search(url.path):
                continue
            prefixes = (str(namespace) + "/", "/api/games/" + namespace.name + "/") if namespace else ()
            direct = any(url.path.startswith(prefix) and
                         PUBLIC_ENDPOINT.fullmatch("/" + url.path[len(prefix):].removeprefix("api/"))
                         for prefix in prefixes)
            if direct or url.path in refs:
                candidates[url.path].append((row, bool(url.query or url.fragment)))
        except (ValueError, TypeError, KeyError):
            continue
    accepted = {}
    gaps = {}
    for path, observations in candidates.items():
        try:
            if any(has_query for _, has_query in observations):
                raise ValueError
            values = [_load_config(row, path) for row, _ in observations]
            # 区分 JSON 中的布尔值、数值和字符串；字段顺序无关。
            canonical = json.dumps(values[0], ensure_ascii=True, sort_keys=True, allow_nan=False)
            if any(json.dumps(v, ensure_ascii=True, sort_keys=True, allow_nan=False) != canonical for v in values[1:]):
                raise ValueError
            accepted[path] = values[0]
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            gaps["公共配置存在条件、动态差异或未识别字段 " + path] = len(observations)
    return accepted, gaps

