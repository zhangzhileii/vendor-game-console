"""用本窗口已录到的图集正文核对支付线格，不产生额外资源请求。"""
import hashlib
import io
import json

from PIL import Image

def payline_signature(capture, row, atlas, has_text):
    if not isinstance(atlas, dict) or not isinstance(atlas.get('url'), str):
        return None
    size, tiles = atlas.get('size'), atlas.get('tiles')
    if (not isinstance(size, list) or len(size) != 2 or any(type(v) is not int or not 1 <= v <= 8192 for v in size)
            or size[0]*size[1] > 16000000 or not isinstance(tiles, list) or not (1 if has_text else 2) <= len(tiles) <= 8):
        return None
    boxes, numbers = set(), set()
    for tile in tiles:
        if not isinstance(tile, list) or len(tile) != 5 or any(type(v) is not int for v in tile):
            return None
        line, x, y, w, h = tile
        if not (0 < line <= 1000 and min(w, h) >= 8 and 0 <= x <= size[0]-w and 0 <= y <= size[1]-h):
            return None
        numbers.add(line)
        boxes.add((x,y,x+w,y+h))
    if len(numbers) != len(tiles) or len(boxes) != len(tiles):
        return None
    if (not row or row['state'] != 'complete' or not row.get('body') or row['status'] != 200
            or not 0 < row['size'] <= 16*1024*1024):
        return None
    try:
        raw = (capture.folder / row['body']).read_bytes()
        with Image.open(io.BytesIO(raw)) as image:
            if image.size != tuple(size):
                return None
            pixels = set()
            for box in boxes:
                crop = image.crop(box).convert('RGBA')
                # 用白底合成后比较，排除全透明的空格和重复贴出的同一张图。
                white = Image.new('RGB', crop.size, 'white')
                white.paste(crop.convert('RGB'), mask=crop.getchannel('A'))
                if all(low==high for low,high in white.getextrema()):
                    return None
                pixels.add(hashlib.sha256(white.tobytes()).hexdigest())
            if len(pixels) < min(2,len(tiles)):
                return None
    except (OSError,ValueError,Image.DecompressionBombError):
        return None
    return json.dumps([hashlib.sha256(raw).hexdigest(),tiles],separators=(',',':'))
