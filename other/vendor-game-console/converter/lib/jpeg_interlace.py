"""将原始 JPEG 解码像素无损保存为 Adam7 PNG。Pillow 仅在出现 JPEG 时需要。"""
import hashlib
import base64
import io
import struct

from png_interlace import convert_png


def verify_browser_pixels(original, png, *, recover_display=True, source_mime="jpeg"):
    """对有附加显示元数据的原件，在断网浏览器中逐字节比较实际绘制的 RGBA。"""
    from image_browser import open_browser
    from playwright.sync_api import sync_playwright, Error
    images = ["data:image/" + mime + ";base64," + base64.b64encode(data).decode("ascii")
              for mime, data in ((source_mime, original), ("png", png))]
    try:
        with sync_playwright() as pw:
            browser = open_browser(pw)
            try:
                page = browser.new_page(offline=True)
                compared = page.evaluate("""async ([urls,recover]) => {
                    const frames = [];
                    let originalCanvas;
                    for (const url of urls) {
                        const img = new Image();
                        img.src = url;
                        await img.decode();
                        const canvas = document.createElement('canvas');
                        canvas.width = img.width;
                        canvas.height = img.height;
                        const ctx = canvas.getContext('2d');
                        ctx.drawImage(img, 0, 0);
                        if (!originalCanvas) originalCanvas=canvas;
                        else if (originalCanvas.width !== img.width || originalCanvas.height !== img.height) return false;
                        frames.push(ctx.getImageData(0, 0, img.width, img.height).data);
                    }
                    if (frames[0].length===frames[1].length && frames[0].every((v,i)=>frames[1][i]===v)) return true;
                    return recover ? originalCanvas.toDataURL("image/png").split(",")[1] : false;
                }""", [images,recover_display])
            finally:
                browser.close()
    except Error:
        raise ValueError(f"原 {source_mime.upper()} 与输出 PNG 的浏览器像素对照未能完成") from None
    if compared is True:
        return None
    if isinstance(compared, str) and recover_display:
        return base64.b64decode(compared,validate=True)
    else:
        raise ValueError(f"原 {source_mime.upper()} 与输出 PNG 的浏览器显示像素不同")


def convert_jpeg(raw):
    try:
        from PIL import Image
    except ImportError:
        raise ValueError("当前 Python 缺少 JPEG 解码依赖 Pillow") from None
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.format != "JPEG" or getattr(source, "n_frames", 1) != 1:
                raise ValueError("原件不是单幅 JPEG")
            width, height = source.size
            if width * height > 12_000_000 or max(width, height) > 32_768:
                raise ValueError("JPEG 像素规模超过转换上限")
            if source.mode not in {"L", "RGB"}:
                raise ValueError("JPEG 色彩模式需要单独校准")
            profile = source.info.get("icc_profile")
            icc_chunks = [v for k, v in source.applist if k == "APP2" and v.startswith(b"ICC_PROFILE")]
            if icc_chunks:
                from PIL import ImageCms
                if not profile or len(profile) < 128 or int.from_bytes(profile[:4], "big") != len(profile):
                    raise ValueError("JPEG 的 ICC 色彩配置不完整")
                parsed = ImageCms.ImageCmsProfile(io.BytesIO(profile))
                if source.mode != "RGB" or parsed.profile.xcolor_space.strip() != "RGB":
                    raise ValueError("JPEG 的 ICC 与原始颜色模式需要单独校准")
            exif = source.getexif()
            if exif.get(274, 1) != 1:
                raise ValueError("JPEG 含 EXIF 旋转或镜像方向，需要核验显示方向")
            spaces = {exif.get(40961, 1), exif.get_ifd(34665).get(40961, 1)}
            if not spaces <= {1, 65535}:
                raise ValueError("JPEG 声明的 EXIF 色彩空间需要单独校准")
            check_display = bool(icc_chunks) or 65535 in spaces
            provenance = []
            for name, value in source.applist:
                if name == "APP2" and value in icc_chunks:
                    continue
                if (name == "APP11" and value.startswith(b"JP") and value[12:16] == b"jumb"
                        and value[20:28] == b"jumdc2pa"):
                    provenance.append(hashlib.sha256(value).hexdigest())
                    check_display = True
                    continue
                if ((name == "APP1" and value.startswith(b"http://ns.adobe.com/xap/1.0/\0")) or
                        (name == "APP13" and value.startswith(b"Photoshop 3.0\x008BIM")) or
                        (name == "APP12" and value.startswith(b"Ducky\0"))):
                    check_display = True
                    continue
                if name == "COM" or (name == "APP0" and value.startswith(b"JFIF\0")):
                    continue
                if name == "APP1" and value.startswith(b"Exif\0\0"):
                    continue
                if name == "APP14" and value.startswith(b"Adobe") and source.info.get("adobe_transform") in (0, 1):
                    continue
                raise ValueError("JPEG 含未识别的应用标记，需要核验显示元数据")
            if getattr(source, "bits", 8) != 8:
                raise ValueError("JPEG 原始位深需要单独处理")
            source.load()
            mode = source.mode
            rgba = source.convert("RGBA").tobytes()
            digest = hashlib.sha256(rgba).hexdigest()
            # 单独创建像素对象，仅保留尺寸与源像素模式，避免把账户或定位元数据带入图片。
            pixels = Image.frombytes(mode, source.size, source.tobytes())
            buffer = io.BytesIO()
            options = {"dpi": source.info["dpi"]} if "dpi" in source.info else {}
            if profile:
                options["icc_profile"] = profile
            pixels.save(buffer, format="PNG", **options)
        result = convert_png(buffer.getvalue())
        with Image.open(io.BytesIO(result)) as check:
            if (check.format != "PNG" or result[28] != 1 or check.mode != mode or
                    check.size != (width, height) or check.convert("RGBA").tobytes() != rgba):
                raise ValueError("JPEG 转为 Adam7 PNG 后像素或尺寸存在差异")
        evidence = {"size_px": [width, height], "source_mode":mode, "rgba_sha256":digest, "interlace":1}
        if profile:
            evidence["source_icc_sha256"] = hashlib.sha256(profile).hexdigest()
        if provenance:
            evidence["source_c2pa_segment_sha256"] = provenance
        if check_display:
            displayed = verify_browser_pixels(raw, result)
            if isinstance(displayed, bytes):
                # 浏览器与 Pillow 的 JPEG 解码器可产生不同的舍入结果；按原页面的实际解码像素保存。
                with Image.open(io.BytesIO(displayed)) as original_frame:
                    if original_frame.size != (width,height):
                        raise ValueError("原 JPEG 浏览器解码尺寸不一致")
                    frame = original_frame.convert("RGBA").tobytes()
                result = convert_png(displayed)
                with Image.open(io.BytesIO(result)) as checked:
                    if result[28]!=1 or checked.convert("RGBA").tobytes()!=frame:
                        raise ValueError("浏览器像素转为 Adam7 后复核失败")
                verify_browser_pixels(raw, result, recover_display=False)
                evidence.update(pillow_rgba_sha256=digest, rgba_sha256=hashlib.sha256(frame).hexdigest(),
                                pixel_reference="原 JPEG 在本机浏览器的解码画面")
            evidence["browser_rgba_equal"] = True
        return result, evidence
    except (OSError, SyntaxError, TypeError, struct.error, Image.DecompressionBombError):
        raise ValueError("JPEG 正文、元数据或解码结果不完整") from None
