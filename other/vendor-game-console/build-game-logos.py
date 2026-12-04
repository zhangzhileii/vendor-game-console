"""把本机已保存且身份相符的原大厅封面登记到 FP 游戏目录。全程离线。"""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import unicodedata
from urllib.parse import urlsplit

from PIL import Image

ROOT = Path(__file__).resolve().parent
from cover_sources import CoverSources, LIMIT, PNG, cdn_url, plain_file
from converter.lib.png_interlace import convert_png


FOLDERS = {'PG': 'PG', 'PP': 'Pragmatic Play', 'RT': 'RedTiger', 'IGT': 'IGT',
           'JILI': 'JILI', 'TADA': 'TADA', 'FC': 'FC', 'WG': 'WG', 'G759': '759', 'ASK': 'ASKME'}


def name_key(name):
    value = unicodedata.normalize('NFKC', name).casefold()
    return ''.join(c for c in value if c.isalnum() or c in '+&#')


def sdsslot_games(repo):
    """仅解析本机 FP 种子清单，不执行 SQL，也不联网下载其中的地址。"""
    records = defaultdict(set)
    for source in (repo / 'backend/prisma/migrations').glob('*fp_games/migration.sql') if repo else ():
        for line in source.read_text(encoding='utf-8').splitlines():
            if not line.lstrip().startswith("('"):
                continue
            fields = [s.replace("''", "'") for s in re.findall(r"'((?:''|[^'])*)'", line)]
            index = next((i for i, s in enumerate(fields) if cdn_url(s)), -1)
            if index >= 3 and index + 1 < len(fields) and fields[0].isdigit():
                records[fields[index + 1].upper(), fields[0]].add((fields[1], fields[2], cdn_url(fields[index])))
    return records


def pg_capture_names(slots):
    recorded = defaultdict(set)
    for manifest in (slots / 'PG').glob('*/*/*/manifest.json') if slots else ():
        try:
            doc = json.loads(manifest.read_bytes())
            game = doc.get('omg_game') or {}
            name = game.get('name')
            if (game.get('category') != 'PG' or not isinstance(name, str) or name != manifest.parents[1].name
                    or game.get('id') != sha256(('PG/' + name).encode('utf8')).hexdigest()):
                continue
            ids = {match[1] for row in doc.get('rows', []) if row.get('method') == 'GET' and row.get('status') == 200
                   and row.get('type') == 'document' and row.get('state') == 'complete' and row.get('size', 0) > 0
                   and (match := re.fullmatch(r'/([1-9][0-9]*)/index\.html', urlsplit(row['url']).path))}
            if len(ids) == 1:
                recorded[ids.pop()].add(name)
        except (OSError, ValueError, TypeError):
            continue
    return recorded


def source_images(games, slots, sdsslot, sources):
    indexed = defaultdict(set)
    for identity, items in sources.catalog.items():
        indexed[identity].update((name_key(name), url) for name,url in items)
    files = defaultdict(list)
    for brand, dirname in FOLDERS.items():
        for img in (slots / dirname).glob('*.png') if slots else ():
            if img.is_file() and not img.is_symlink():
                files[brand, name_key(img.stem)].append(img)
    titles = Counter((g['brand'], name_key(g['nameEn'])) for g in games)
    seed = sdsslot_games(sdsslot)
    recorded = pg_capture_names(slots)
    for g in games:
        brand, code = g['brand'], g['externalId']
        names = {name_key(g['name']), name_key(g['nameEn'])}
        urls = {url for name, url in indexed[brand, code] if name in names}
        evidence = sorted((en, url) for en, zh, url in seed[brand, code] if
                          name_key(en) == name_key(g['nameEn']) or name_key(zh) == name_key(g['name']))
        urls.update(url for _, url in evidence)
        options = []
        if len(urls) == 1:
            url = urls.pop()
            originals = sorted(sources.saved.get(url, ()))
            # 同一地址若保存了多个不同版本，不用单纯的 URL 缓存关联图片。
            if len({sha256(f.read_bytes()).digest() for f in originals}) <= 1:
                original = originals[0] if originals else None
                cache_keys = [url]
                if original:
                    info = original.stat()
                    cache_keys.insert(0, f'{url}/{info.st_size}/{info.st_mtime_ns}')
                for cache in sources.caches:
                    for key in cache_keys:
                        cached = cache / (sha256(key.encode()).hexdigest()+'.png')
                        if plain_file(cached):
                            options.append(('archive-id-name',cached,original))
                if original:
                    options.append(('archive-id-name',original,original))
            local = sources.routes.get((brand,code))
            if local:
                options.append(('archive-id-name',local,local))
        nk = (brand, name_key(g['nameEn']))
        if titles[nk] == 1 and len(files[nk]) == 1:
            options.append(('provider-title', files[nk][0], files[nk][0]))
        if len(evidence) == 1:
            matches = files[brand, name_key(evidence[0][0])]
            if len(matches) == 1:
                options.append(('fp-id-localized-title', matches[0], matches[0]))
        if brand == 'PG' and len(recorded[code]) == 1:
            matches = files[brand, name_key(next(iter(recorded[code])))]
            if len(matches) == 1:
                options.append(('captured-provider-id', matches[0], matches[0]))
        yield 'tes-' + code, options


def pixels(raw):
    if len(raw) > LIMIT:
        raise ValueError('图片体积超出上限')
    with Image.open(BytesIO(raw)) as im:
        if im.width * im.height > 12_000_000 or getattr(im, 'is_animated', False):
            raise ValueError('不支持该图片的尺寸或动画')
        im.verify()
    with Image.open(BytesIO(raw)) as im:
        palette = im.getpalette() if im.mode == 'P' else None
        return im.size, im.convert('RGBA').tobytes(), palette


def checked_image(file, original):
    if file.stat().st_size > LIMIT:
        raise ValueError('封面文件超过上限')
    candidate = file.read_bytes()
    if candidate.startswith(PNG):
        encoded = candidate if candidate[28:29] == b'\x01' else convert_png(candidate)
    else:
        pixels(candidate)
        with Image.open(BytesIO(candidate)) as image:
            stream = BytesIO()
            image.save(stream, format='PNG')
            encoded = convert_png(stream.getvalue())
    if not encoded.startswith(PNG) or encoded[28:29] != b'\x01':
        raise ValueError('封面未通过 Adam7 校验')
    size, rgba, palette = pixels(encoded)
    source_size = None
    if original:
        raw = candidate if file == original else original.read_bytes()
        source_size = len(raw)
        if raw != encoded:
            original_size, original_rgba, original_palette = pixels(raw)
            if (size != original_size or rgba != original_rgba or
                    original_palette is not None and palette != original_palette):
                raise ValueError('图片重编码后的尺寸、像素、透明度或调色板不符')
    else:
        try:
            stats = json.loads(file.with_suffix('.json').read_bytes())
            if stats.get('png_bytes') == len(encoded) and type(stats.get('source_bytes')) is int:
                source_size = stats['source_bytes']
        except (OSError, ValueError):
            pass
    return encoded, size, source_size, encoded == candidate


def put_file(directory, data):
    digest = sha256(data).hexdigest()
    destination = directory / (digest + '.png')
    if not plain_file(destination) or sha256(destination.read_bytes()).hexdigest() != digest:
        atomic_write(destination, data)
    return digest


def atomic_write(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        staging = Path(out.name)
        out.write(data)
    try:
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


def read_materials(directory, section):
    if directory is None:
        return {}
    index = directory / 'index.json'
    if not plain_file(index):
        raise ValueError('素材索引缺失：' + str(index))
    document = json.loads(index.read_bytes())
    if document.get('version') != 1 or not isinstance(document.get(section), dict):
        raise ValueError('素材索引格式无效：' + str(index))
    return document[section]


def material_png(directory, item):
    digest = item['sha256']
    if not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
        raise ValueError('素材 SHA256 格式无效')
    filename = item.get('file', digest + '.png')
    if not re.fullmatch(re.escape(digest) + r'\.(?:png|jpe?g|webp)', filename):
        raise ValueError('素材文件名与摘要不一致')
    file = directory / filename
    if not plain_file(file) or file.stat().st_size > LIMIT or sha256(file.read_bytes()).hexdigest() != digest:
        raise ValueError('素材文件缺失或 SHA256 不一致：' + filename)
    png, (width, height), input_bytes, _ = checked_image(file, file)
    return png, {'width':width, 'height':height, 'bytes':len(png), 'inputBytes':input_bytes, 'inputSha256':digest}


def provenance(item):
    digest = item.get('sourceSha256', item['sha256'])
    size = item.get('originalBytes')
    if not re.fullmatch('[a-f0-9]{64}', str(digest)) or size is not None and (type(size) != int or not 0 < size <= LIMIT):
        raise ValueError('原始素材摘要或大小无效')
    return {'sourceSha256': digest, 'sourceBytes': size}


def source_url(value):
    url = urlsplit(value)
    if url.scheme != 'https' or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError('封面证据必须是公开的 HTTPS 页面或图片地址')
    return value


def official_games(directory, games, output):
    catalog = {'tes-' + game['externalId']: game for game in games}
    title_counts = Counter((game['brand'],name_key(game['nameEn'])) for game in games)
    approved = {}
    for key, item in read_materials(directory, 'games').items():
        game = catalog.get(key)
        if (not isinstance(item,dict) or not game or item.get('brand') != game['brand']
                or item.get('externalId') != game['externalId']
                or name_key(str(item.get('nameEn',''))) != name_key(game['nameEn'])):
            raise ValueError('官方素材身份与 FP 游戏目录不一致：' + key)
        urls = {field:source_url(item[field]) for field in ('sourcePage','sourceImage')}
        detail = {}
        method = 'official-provider-id'
        if item.get('match') == 'provider-title':
            provider_id = str(item.get('providerGameId',''))
            title = str(item.get('providerTitle',''))
            identity = (game['brand'], name_key(game['nameEn']))
            if (not re.fullmatch('[a-zA-Z0-9_-]{1,64}',provider_id)
                    or not title or name_key(title) != identity[1] or title_counts[identity] != 1):
                raise ValueError('官网游戏标题无法唯一匹配 FP 厂牌与游戏：' + key)
            detail = {'providerGameId':provider_id,'providerTitle':title}
            method = 'official-provider-title'
        elif 'match' in item:
            raise ValueError('未知官网封面匹配规则：' + key)
        if item['brand'] == 'PG' and 'pgid' in item:
            gid = item.get('gid')
            if (str(item['pgid']) != game['externalId'] or type(gid) != int or gid <= 0
                    or urls['sourcePage'] != f'https://www.pgsoft.com/en/games/{gid}/'
                    or urlsplit(urls['sourceImage']).hostname not in ('www.pgsoft.com','pgsoft.com')):
                raise ValueError('PG 官网详情页编号或原厂游戏 ID 不一致：' + key)
            detail = {'providerGameId':item['pgid'],'providerPageId':gid,'providerTitle':item.get('title')}
        png, meta = material_png(directory,item)
        meta.update(provenance(item))
        if meta['sourceBytes'] is None:
            meta['sourceBytes'] = meta['inputBytes']
        if item.get('pngBytes') is not None and item['pngBytes'] != meta['bytes']:
            raise ValueError('登记的 Adam7 成品大小不一致：' + key)
        approved[key] = {**meta, **urls, **detail, 'method':method,'sha256':put_file(output,png)}
    return approved


def brand_logos(directory, games, output):
    known = {g['brand'] for g in games}
    result = {}
    for brand, item in read_materials(directory, 'brands').items():
        if brand not in known or not isinstance(item,dict) or not isinstance(item.get('source'),str) or not item['source']:
            raise ValueError('厂牌图标身份或来源无效：' + brand)
        png, meta = material_png(directory,item)
        meta.update(provenance(item))
        if meta['sourceBytes'] is None:
            meta['sourceBytes'] = meta['inputBytes']
        if item.get('sourcePage'):
            meta['sourcePage'] = source_url(item['sourcePage'])
            source_url(item['source'])
        if 'sourceFormat' in item:
            if item['sourceFormat'] not in ('svg','png','jpeg','webp'):
                raise ValueError('厂牌原图格式无效：' + brand)
            meta['sourceFormat'] = item['sourceFormat']
        for expected, actual in (('width','width'),('height','height'),('pngBytes','bytes')):
            if expected in item and item[expected] != meta[actual]:
                raise ValueError('厂牌 PNG 尺寸或大小与登记不一致：' + brand)
        result[brand] = {**meta,'method':'provider-logo','kind':'provider','brand':brand,
                        'source':item['source'],'sha256':put_file(output,png)}
    return result


def copy_previous(directory, registry, old, key):
    if not re.fullmatch(r'[a-f0-9]{64}',str(old.get('sha256',''))):
        raise ValueError('已有封面摘要无效：'+key)
    file = registry / (old['sha256'] + '.png')
    if not plain_file(file) or file.stat().st_size != old.get('bytes') or file.stat().st_size > LIMIT:
        raise ValueError('已有封面缺失或大小不匹配：'+key)
    data = file.read_bytes()
    if (not data.startswith(PNG) or data[28:29]!=b'\x01' or sha256(data).hexdigest()!=old['sha256']
            or pixels(data)[0]!=(old.get('width'),old.get('height'))):
        raise ValueError('已有封面文件与索引不匹配：'+key)
    put_file(directory,data)
    return old


def build(slots, directory, sdsslot, sources, prior=None, official=None, brands=None):
    games = json.loads((ROOT / 'tes-catalog.json').read_bytes())['games']
    directory = directory.resolve()
    directory.mkdir(parents=True,exist_ok=True)
    result = official_games(official, games, directory)
    providers = brand_logos(brands, games, directory)
    rejected = 0
    previous = {}
    registry = (prior or directory).resolve()
    index_file = registry/'index.json'
    if plain_file(index_file):
        stored = json.loads(index_file.read_bytes())
        if stored.get('version') != 1 or not isinstance(stored.get('games'),dict):
            raise ValueError('已有封面索引格式无效')
        previous = stored['games']
        for brand, old in stored.get('brands',{}).items():
            if brand not in providers and brand in {g['brand'] for g in games}:
                providers[brand] = copy_previous(directory, registry, old, brand)
    for game, options in source_images(games, slots, sdsslot, sources):
        if game in result:
            continue
        if game in previous and previous[game].get('method') in ('official-provider-id','official-provider-title'):
            result[game] = copy_previous(directory, registry, previous[game], game)
            continue
        for method, file, original in options:
            try:
                png, (width, height), source_size, _ = checked_image(file, original)
            except (OSError, ValueError, Image.DecompressionBombError):
                rejected += 1
                continue
            digest = put_file(directory, png)
            result[game] = {'sha256': digest, 'width': width, 'height': height, 'bytes': len(png),
                            'sourceBytes': source_size, 'method': method}
            break
        if game not in result and game in previous:
            result[game] = copy_previous(directory, registry, previous[game], game)
    index = {'version': 1, 'games': result, 'brands': providers}
    atomic_write(directory / 'index.json', (json.dumps(index, ensure_ascii=False, indent=1) + '\n').encode())
    print(json.dumps({'catalog':len(games),'matched':len(result),'unmatched':len(games)-len(result),
        'images':len({r['sha256'] for r in result.values()}),'methods':Counter(r['method'] for r in result.values()),
        'providerLogos':len(providers),'rejectedCandidates':rejected},ensure_ascii=False))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--slots',type=Path,help='本地厂商目录，每个子目录放原版大厅封面')
    parser.add_argument('--sdsslot',type=Path,help='可选，含 FP 目录种子 SQL 的项目')
    parser.add_argument('--archives',type=Path,action='append',default=[],help='本地抓取归档根目录或单批目录，可重复')
    parser.add_argument('--cover-cache',type=Path,action='append',default=[],help='可选，已保存的大厅封面缓存，可重复')
    parser.add_argument('--demo',type=Path,help='可选，含原版封面和对应卡片 index.html 的目录')
    parser.add_argument('--library',type=Path,help='可选，经过验证的已有封面索引目录，补齐未重新匹配的记录')
    parser.add_argument('--official-covers',type=Path,help='含经核实的官方游戏封面及来源索引，默认 instance/official-covers')
    parser.add_argument('--brand-covers',type=Path,help='厂牌图标及来源索引，默认 cover-materials/brands')
    parser.add_argument('--output',type=Path,default=ROOT/'instance/game-logos')
    args=parser.parse_args()
    for folder in [args.slots,args.sdsslot,args.demo,args.library,args.official_covers,args.brand_covers,*args.archives,*args.cover_cache]:
        if folder is not None and not folder.is_dir():
            parser.error('素材目录不存在：'+str(folder))
    sources=CoverSources(args.archives,args.cover_cache,args.demo)
    default_official, default_brands = ROOT/'instance/official-covers', ROOT/'cover-materials/brands'
    build(args.slots,args.output,args.sdsslot,sources,args.library,
          args.official_covers or (default_official if default_official.is_dir() else None),
          args.brand_covers or (default_brands if default_brands.is_dir() else None))
