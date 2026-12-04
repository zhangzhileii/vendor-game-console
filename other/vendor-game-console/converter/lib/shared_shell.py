"""在转换验收阶段沿用发布器已锁定的同源 PG 共享包。"""
import hashlib
import json
from pathlib import Path
import re

SHARED = re.compile(r"shared/([0-9a-f]{10})/(?:[0-9a-f]{10}|builtins/internal/(?:config|index|(?:import|native)/[0-9a-f]{2}/[0-9a-f-]+))\.[0-9a-f]{5}\.(?:js|css|png|json|mp3|ogg)$")
MIMES = {".js":"text/javascript", ".json":"application/json", ".css":"text/css", ".png":"image/png",
         ".mp3":"audio/mpeg", ".ogg":"audio/ogg"}
DIGEST = re.compile("[0-9a-f]{64}")
# 已交付且交付清单、同源脚本及对象 SHA 核对过的另一个 PG 壳版本。
# 未安装或重建的交付可跳过；这里只能补 shared 下的版本化公共文件。
SHARED_INDEXES = (("PG-110-恐龙帝国", "a21f6413e2b76177cf21b81638ec09ab9f5d6a8ab0676b8541c147ba90d3672b"),)
# 原版浏览器打开菜单时实际请求的公用说明和菜单结构。玩法与赔率取自本款。
COMMON_RULE_ASSETS = {
    "shared/2c6e37b73c/aa00e4ed9b.9f1e9.json",
    "shared/2c6e37b73c/03e51d9de2.5d961.json",
    "shared/2c6e37b73c/9fa5069d09.7d597.json",
    "shared/2c6e37b73c/cf68ca2e28.d2228.json",
    "shared/2c6e37b73c/ef7c45e3cc.eb59b.css",
    "shared/2c6e37b73c/fb93b6cdba.91d99.css",
    "shared/2c6e37b73c/390aa8bf2e.1fce4.png",
    "shared/2c6e37b73c/4cd16c666f.3d8b2.png",
}
COMMON_RULE_INDEX_SHA = "84fc5fe80fac04889faa52b310df1b74666cd81edc6c7f83f810a6b5e6bd2b98"


def same_version_assets(staging, assets, config=None):
    observed = {item["origin"]+item["path"]:item["source_sha256"] for item in assets if item["path"].startswith("/shared/")}
    if not observed:
        return []
    config = config or Path(__file__).resolve().parents[2]/"instance/gtt-publish.json"
    if not config.is_file():
        return []
    pairs = {(entry["pgShellAssets"], entry["pgShellIndexSha256"]) for entry in json.loads(config.read_bytes()).get("environments",[])
             if entry.get("pgShellAssets") and entry.get("pgShellIndexSha256")}
    console = config.parent.parent.resolve()
    donors = [(Path(directory).resolve().parents[1], signature, True, None) for directory,signature in sorted(pairs)]
    donors += [(console/"completed"/"FP"/name/"frontend",signature,False,None)
               for name,signature in SHARED_INDEXES]
    donors.append((console.parent.parent/"games/sdstest.ink/wild-ape/frontend",
                   COMMON_RULE_INDEX_SHA, False, COMMON_RULE_ASSETS))
    found = []
    known_paths = {item["path"] for item in assets}
    for donor, signature, configured, allowed_paths in donors:
        if not (donor/"fixtures/resource-index.json").is_file():
            continue
        index = (donor/"fixtures/resource-index.json").read_bytes()
        if hashlib.sha256(index).hexdigest() != signature:
            if configured:
                raise ValueError("发布器登记的 PG 共享原件索引摘要不符")
            continue
        by_source = {row["source"]:row for row in json.loads(index)["resources"] if row["path"].startswith("shared/")}
        admitted = set()
        for url, digest in observed.items():
            if url not in by_source or by_source[url]["source_sha256"] != digest:
                continue
            prefix, name = url.rsplit("/",1)
            if name == "index.js":
                admitted.add(prefix)
            elif name == "index.json":
                # 壳的索引和入口脚本两项都要同域同版本。
                mains = [u for u in by_source if u.startswith(prefix+"/") and SHARED.fullmatch(by_source[u]["path"])
                         and u.endswith(".js") and observed.get(u)==by_source[u]["source_sha256"]]
                if mains:
                    admitted.add(prefix)
        for url, row in by_source.items():
            name = row["path"]
            if allowed_paths is not None and name not in allowed_paths:
                continue
            match = SHARED.fullmatch(name)
            if not match or "/"+name in known_paths or not url.endswith("/"+name):
                continue
            origin = url[:-(len(name)+1)]
            if origin+"/shared/"+match[1] not in admitted:
                continue
            if not DIGEST.fullmatch(row["source_sha256"]) or not DIGEST.fullmatch(row["sha256"]):
                raise ValueError("已登记共享原件缺少内容摘要")
            file = (donor/name).resolve(strict=True)
            if not file.is_relative_to(donor) or not file.is_file() or file.stat().st_size!=row["size"]:
                raise ValueError("PG 共享原件文件路径或长度不符")
            data = file.read_bytes()
            if hashlib.sha256(data).hexdigest()!=row["sha256"]:
                raise ValueError("PG 共享原件文件摘要不符")
            ext=file.suffix
            if ext==".png" and (len(data)<33 or data[:8]!=b"\x89PNG\r\n\x1a\n" or data[12:16]!=b"IHDR" or data[28]!=1):
                raise ValueError("PG 共享图片的 Adam7 标记不符")
            if ext!=".png" and row["source_sha256"]!=row["sha256"]:
                # 不把在另一成品中改过相对引用的配置或脚本直接当原版。
                continue
            relative = "client/objects/"+row["sha256"]+ext
            destination = staging/relative
            destination.parent.mkdir(parents=True,exist_ok=True)
            if destination.exists():
                if hashlib.sha256(destination.read_bytes()).hexdigest()!=row["sha256"]:
                    raise ValueError("已有共享资源对象与登记摘要不一致")
            else:
                destination.write_bytes(data)
            found.append(dict(path="/"+name, origin=origin, mime=MIMES[ext], file=relative, source_sha256=row["source_sha256"],
                              sha256=row["sha256"],source_bytes=row["source_size"],output_bytes=row["size"],
                              shared_index_sha256=signature))
            known_paths.add("/"+name)
    return found
