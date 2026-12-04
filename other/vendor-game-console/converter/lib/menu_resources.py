"""将原版规则资料中的图片引用指向同一抓取的静态文件。"""
import json
import re
from html import escape, unescape
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit

from static_client import address
from ways_engine import CaptureGap


CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^()\s'"]+))\s*\)""", re.I)
BITMAP = re.compile(r'\.(?:png|jpe?g|webp|avif|gif|bmp|svg|ico)$', re.I)
MENU_JSON = re.compile(rb'"(?:img_src|game_rules|paytable|rules|paylines|rules_img)"', re.I)
SRCSET_URL = re.compile(r'(^|,\s*|\s+)(data:[^\s]+|[^,\s]+)', re.I)


def url_value(match):
    return next(v for v in match.groups() if v is not None)


def json_images(node):
    if isinstance(node, str):
        if len(node) <= 8192 and not re.search(r'[\s<>]', node) and BITMAP.search(node.split('?')[0].split('#')[0]):
            yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from json_images(value)
    elif isinstance(node, list):
        for value in node:
            yield from json_images(value)


def references(path, raw):
    if path.endswith('.css'):
        return [url_value(m) for m in CSS_URL.finditer(raw.decode('utf-8-sig'))]
    if path.endswith('.json') and MENU_JSON.search(raw):
        return list(json_images(json.loads(raw)))
    return []


def local_reference(value, base, routes):
    if not value or value.startswith('#') or value.lower().startswith(('data:', 'blob:')):
        return value
    try:
        absolute = urljoin(base, value)
        origin, path = address(absolute)
    except (ValueError, UnicodeError):
        return value
    target = routes.get(origin + path)
    if target is not None:
        fragment = urlsplit(absolute).fragment
        return quote(target, safe='/.-_~') + ('#' + quote(fragment, safe='.-_~') if fragment else '')
    if value.lower().startswith(('https://', 'http://', '//')) and BITMAP.search(path):
        raise CaptureGap('规则或样式引用的原图缺少同版抓取正文：' + origin + path + '。请展开原版规则和赔付表，加载该图后保存。')
    # PG 的原版加载器会把部分相对图集名解析为版本化文件名，留给原加载器处理。
    return value


def localize_document(raw, suffix, base, routes):
    if suffix == '.css':
        def replace(match):
            value = url_value(match)
            target = local_reference(value, base, routes)
            return match[0] if target == value else 'url("' + target + '")'
        return CSS_URL.sub(replace, raw.decode('utf-8')).encode('utf-8')
    if suffix == '.json' and MENU_JSON.search(raw):
        doc = json.loads(raw)
        replacements = {v: target for v in json_images(doc) if (target := local_reference(v, base, routes)) != v}
        if replacements:
            def rewrite(value):
                if isinstance(value, list):
                    return [rewrite(v) for v in value]
                if isinstance(value, dict):
                    return {k: rewrite(v) for k,v in value.items()}
                return replacements.get(value, value) if isinstance(value, str) else value
            return json.dumps(rewrite(doc), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return raw


def localize_html(html, base, routes):
    """只改真实标签和样式中的地址，原版入口的脚本、格式与加载顺序保持原样。"""
    edits = []
    lines = [0] + [m.end() for m in re.finditer('\n', html)]
    attribute = re.compile(r"""(\s+)([^\s=/>]+)(\s*=\s*)(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")

    def css(value):
        return localize_document(value.encode(), '.css', base, routes).decode()

    class Tags(HTMLParser):
        style = False

        def absolute_pos(self):
            line, col = self.getpos()
            return lines[line-1] + col

        def handle_starttag(self, tag, attrs):
            self.style = tag == 'style'
            attrs = dict(attrs)
            if 'style' not in attrs and tag not in ('img','source','link'):
                return
            def adjust(m):
                name = m[2].lower()
                value = unescape(next(v for v in m.groups()[3:] if v is not None))
                if name == 'style':
                    local = css(value)
                elif ((name == 'src' and tag in ('img', 'source')) or
                      (name == 'href' and tag == 'link' and (attrs.get('as') == 'image' or 'stylesheet' in (attrs.get('rel') or '').split()))):
                    local = local_reference(value, base, routes)
                elif name in ('srcset','imagesrcset') and tag in ('img','source','link'):
                    local = SRCSET_URL.sub(lambda v: v[1]+local_reference(v[2],base,routes),value)
                else:
                    return m[0]
                return m[0] if local == value else m[1]+m[2]+m[3]+'"'+escape(local,quote=True)+'"'
            original = self.get_starttag_text()
            target = attribute.sub(adjust, original)
            if target != original:
                offset = self.absolute_pos()
                edits.append((offset,offset+len(original),target))

        def handle_endtag(self, tag):
            if tag == 'style':
                self.style = False

        def handle_data(self, data):
            if self.style and (target := css(data)) != data:
                offset = self.absolute_pos()
                edits.append((offset,offset+len(data),target))

    parser = Tags(convert_charrefs=False)
    parser.feed(html)
    parser.close()
    for start,end,target in reversed(edits):
        html = html[:start] + target + html[end:]
    return html
