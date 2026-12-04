"""确定抓取正文本身的格式；保留浏览器交付的原始字节。"""
from pathlib import PurePosixPath
from urllib.parse import urlsplit


MIME_EXTENSIONS = {
    'text/html': '.html', 'application/xhtml+xml': '.html', 'text/css': '.css',
    'application/javascript': '.js', 'text/javascript': '.js', 'application/x-javascript': '.js',
    'text/ecmascript': '.js', 'application/ecmascript': '.js', 'application/json': '.json',
    'text/json': '.json', 'application/xml': '.xml', 'text/xml': '.xml',
    'image/png': '.png', 'image/jpeg': '.jpg', 'image/gif': '.gif', 'image/webp': '.webp',
    'image/avif': '.avif', 'image/svg+xml': '.svg', 'image/x-icon': '.ico',
    'audio/mpeg': '.mp3', 'audio/mp4': '.m4a', 'audio/ogg': '.ogg', 'audio/wav': '.wav',
    'video/mp4': '.mp4', 'video/webm': '.webm', 'audio/webm': '.webm',
    'application/wasm': '.wasm', 'font/woff': '.woff', 'font/woff2': '.woff2',
    'font/ttf': '.ttf', 'font/otf': '.otf', 'application/zip': '.zip',
    'application/gzip': '.gz', 'text/plain': '.txt', 'application/x-www-form-urlencoded': '.txt',
}
URL_EXTENSIONS = frozenset(MIME_EXTENSIONS.values()) | {'.jpeg', '.mjs', '.atlas', '.plist', '.jsonl', '.ktx', '.ktx2'}
SIGNATURES = (
    (b'\x89PNG\r\n\x1a\n', '.png'), (b'\xff\xd8\xff', '.jpg'),
    (b'GIF87a', '.gif'), (b'GIF89a', '.gif'), (b'OggS', '.ogg'), (b'ID3', '.mp3'),
    (b'wOFF', '.woff'), (b'wOF2', '.woff2'), (b'OTTO', '.otf'), (b'\0asm', '.wasm'),
    (b'PK\x03\x04', '.zip'), (b'\x1f\x8b\x08', '.gz'),
    (b'\xabKTX 11\xbb\r\n\x1a\n', '.ktx'), (b'\xabKTX 20\xbb\r\n\x1a\n', '.ktx2'),
)


def declared_extension(mime, url=''):
    media = (mime or '').partition(';')[0].strip().lower()
    if media in MIME_EXTENSIONS:
        return MIME_EXTENSIONS[media]
    if media.endswith(('+json', '+xml')):
        return '.' + media.rsplit('+', 1)[1]
    ext = PurePosixPath(urlsplit(url or '').path).suffix.lower()
    return ext if ext in URL_EXTENSIONS else '.bin'


def body_extension(head, declared):
    for signature, ext in SIGNATURES:
        if head.startswith(signature):
            return ext
    if head[:4] == b'RIFF':
        if head[8:12] == b'WEBP':
            return '.webp'
        if head[8:12] == b'WAVE':
            return '.wav'
    if head[4:8] == b'ftyp':
        if head[8:12] in (b'avif', b'avis'):
            return '.avif'
        if head[8:12] == b'M4A ':
            return '.m4a'
    if head.lstrip().lower().startswith((b'<!doctype html', b'<html')):
        return '.html'
    return declared
