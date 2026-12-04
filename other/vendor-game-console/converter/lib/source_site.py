"""从采集站点或大厅导航识别来源，保留缺少来源的旧批次。"""
import re
from pathlib import Path
from urllib.parse import urlsplit


UNKNOWN = "未识别网站"
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def hostname(value):
    if not isinstance(value, str) or not value or "\\" in value:
        return None
    try:
        url = urlsplit(value if "://" in value else "https://" + value)
        host = (url.hostname or "").rstrip(".").encode("idna").decode("ascii").lower()
        if url.scheme not in ("http", "https") or url.username is not None or url.password is not None:
            return None
        if len(host) > 253 or len(host.split(".")) < 2 or not all(LABEL.fullmatch(s) for s in host.split(".")):
            return None
        if Path(host).is_reserved():
            return None
        return host
    except (UnicodeError, ValueError):
        return None


def capture_site(header, records, har):
    explicit = header.get("capture_site") or header.get("_capture_site")
    if explicit:
        site = hostname(explicit)
        if not site:
            raise ValueError("抓取索引中的来源网站无效")
        return site
    if not har and header.get("url"):
        site = hostname(header["url"])
        if site and (site in ("omgapi.cc", "sdstest.ink") or urlsplit(header["url"]).path in ("", "/", "/game", "/lobby")):
            return site
    if har and isinstance(header.get("pages"), list):
        pages = {p["id"]: p["title"] for p in header.get("pages", []) if isinstance(p, dict)
                 and isinstance(p.get("id"), str) and isinstance(p.get("title"), str)
                 and p["title"].startswith(("https://", "http://"))}
        hosts = {hostname(url) for record in records if isinstance(record, dict)
                 and isinstance(record.get("request"), dict) and isinstance(record.get("pageref"), str)
                 and (url := pages.get(record["pageref"])) and record["request"].get("url") == url
                 and str(record.get("_resourceType", "")).lower() == "document"}
        hosts.discard(None)
        if len(hosts) == 1:
            return hosts.pop()
        if len(hosts) > 1:
            raise ValueError("HAR 包含多个来源页面，请按来源网站分别转换")
    # 旧 HAR 可能只有网络记录。仅承认已知大厅的实际导航或游戏启动请求。
    sites = set()
    for item in records:
        if not isinstance(item, dict):
            continue
        req = item.get("request") if har else item
        if not isinstance(req, dict):
            continue
        value = req.get("url")
        site = hostname(value)
        if site in ("omgapi.cc", "sdstest.ink"):
            path = urlsplit(value).path
            if str(item.get("_resourceType", item.get("type", ""))).lower() == "document" or path in ("", "/", "/game") or (
                    site == "sdstest.ink" and path.startswith("/api/v1/games/")):
                sites.add(site)
    if len(sites) > 1:
        raise ValueError("该抓取含多个来源大厅，请分别导出")
    return next(iter(sites), UNKNOWN)


def batch_site(batches):
    sites = {item.get("capture_site", UNKNOWN) for item in batches}
    if len(sites) > 1:
        raise ValueError("所选批次的来源网站不一致，请按网站分别转换")
    return next(iter(sites), UNKNOWN)


def site_folder(parent, site):
    if site != UNKNOWN and hostname(site) != site:
        raise ValueError("无效的来源网站目录")
    folder = parent / site
    if folder.resolve() != folder or (folder / "package.json").exists():
        raise ValueError("来源网站目录与已有项目或链接冲突")
    folder.mkdir(exist_ok=True)
    return folder
