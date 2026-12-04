"""只读本地的大厅目录、封面正文和缓存。"""
from collections import defaultdict
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
import json
import re

CDN = "https://cdn.777sslot.com/common/game_icon_shu/"
LIMIT = 12 * 1024 * 1024
PNG = b"\x89PNG\r\n\x1a\n"


def cdn_url(value):
    if not isinstance(value, str) or not value.startswith(CDN) or len(value) > 600:
        return None
    url = urlsplit(value)
    tail = unquote(value[len(CDN):])
    if (url.query or url.fragment or not tail.lower().endswith(".png")
            or any(part in ("", ".", "..") for part in tail.split("/"))
            or any(ord(c) < 32 or c in "\\%?#" for c in tail)):
        return None
    return CDN + quote(tail, safe="/")


class HallCards(HTMLParser):
    def __init__(self):
        super().__init__()
        self.card = None
        self.cards = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "article":
            self.card = {"brand": attrs.get("data-provider", "")}
        if self.card is None:
            return
        if tag == "img" and re.fullmatch(r"/demo/[\w.-]+", attrs.get("src", "")):
            self.card["file"] = attrs["src"].split("/")[-1]
        code = attrs.get("data-launch", "")
        if re.fullmatch(r"[A-Za-z0-9_-]{1,100}", code) and self.card.get("file"):
            self.cards[code] = self.card.copy()

    def handle_endtag(self, tag):
        if tag == "article":
            self.card = None


def plain_file(file):
    return file.is_file() and file.absolute() == file.resolve()


class CoverSources:
    def __init__(self, roots, caches, demo):
        self.caches = [p.resolve() for p in caches]
        self.catalog = defaultdict(set)
        self.saved = defaultdict(set)
        self.routes = {}
        for root in roots:
            root = root.resolve()
            manifests = {root/"manifest.json", *root.glob("*/manifest.json"), *root.glob("*/*/manifest.json")}
            for manifest in sorted(manifests):
                if plain_file(manifest):
                    self.read_archive(manifest)
        if demo:
            index = demo.resolve()/"index.html"
            if plain_file(index):
                parser = HallCards()
                parser.feed(index.read_text("utf8"))
                key = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
                local = {(v["brand"],key(k)):index.parent/v["file"] for k,v in parser.cards.items()}
                for (brand, code), items in self.catalog.items():
                    files = {local.get((brand.lower(),key(name)), url) for name,url in items}
                    if len(files) == 1:
                        match = next(iter(files))
                        if isinstance(match,Path) and plain_file(match):
                            self.routes[brand,code] = match

    def read_archive(self, manifest):
        try:
            document = json.loads(manifest.read_bytes())
        except (OSError, ValueError):
            return
        if not isinstance(document,dict):
            return
        for row in document.get("rows", []):
            if not isinstance(row,dict) or row.get("method")!="GET" or row.get("status")!=200 or row.get("state")!="complete":
                continue
            url, body, size = row.get("url"), row.get("body"), row.get("size")
            if not isinstance(url,str) or not isinstance(body,str) or type(size) is not int or not 0 < size <= LIMIT:
                continue
            catalog = url.split("?",1)[0]=="https://sdstest.ink/api/v1/games/catalog"
            cover = cdn_url(url)
            if not catalog and not cover:
                continue
            if re.fullmatch(r"bodies/[\w.-]+",body) is None:
                continue
            file = manifest.parent/body
            if not plain_file(file) or file.stat().st_size != size:
                continue
            expected = row.get("sha256")
            if expected and sha256(file.read_bytes()).hexdigest()!=expected:
                continue
            if cover:
                self.saved[cover].add(file)
                continue
            try:
                hall = json.loads(file.read_bytes())
            except (OSError,ValueError):
                continue
            for item in hall.get("items",[]) if isinstance(hall,dict) else []:
                if not isinstance(item,dict) or not isinstance(item.get("id"),str):
                    continue
                meta = item.get("metadata") or {}
                image = cdn_url(meta.get("imageUrl")) if isinstance(meta,dict) else None
                if image:
                    self.catalog[str(meta.get("brand","")).upper(),str(item.get("externalId",""))].add((str(item.get("name","")),image))
