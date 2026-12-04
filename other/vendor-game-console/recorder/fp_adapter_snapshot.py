"""发布时保存经过测试的源码和只读模板。存储目录只按内容摘要寻址。"""
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile


class SnapshotError(RuntimeError):
    pass


_FORMAT = b"fp-adapter-snapshot-v1\0"
_CODE = {".py", ".ts", ".js", ".mjs", ".cjs"}


def members(root):
    root = Path(root)
    paths = [root / "tes-catalog.json"]
    for path in (root / "recorder").iterdir():
        if path.suffix in {".py", ".js"} and not path.name.startswith("test_"):
            paths.append(path)
    paths.extend((root / "recorder/protocol").glob("*_schema.json"))
    converter = root / "converter"
    paths.extend(path for path in converter.iterdir() if path.suffix in _CODE)
    library = converter / "lib"
    paths.extend(path for path in library.rglob("*") if path.suffix in _CODE)
    paths.extend(library.glob("*_schema.json"))
    templates = library / "typescript"
    paths.extend(path for path in templates.rglob("*") if path.suffix in {".css", ".html", ".json"})
    return sorted(paths, key=lambda p: p.relative_to(root).as_posix())


def check_path(path, root):
    if not path.is_file() or path.resolve() != root.resolve() / path.relative_to(root):
        raise SnapshotError("适配版本含有缺失文件或外部链接")


def revision(root, *, strict=False):
    root = Path(root)
    files = members(root)
    if strict:
        allowed = set(files)
        for directory, folders, names in os.walk(root, followlinks=False):
            for name in folders + names:
                path = Path(directory) / name
                st = path.lstat()
                if (stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                        or name in names and path not in allowed):
                    raise SnapshotError("适配快照中存在未经发布的额外文件或链接")
    h = hashlib.sha256(_FORMAT)
    for path in files:
        if not strict:
            check_path(path, root)
        h.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        h.update(hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def location(marker, stamp):
    if not re.fullmatch(r"[a-f0-9]{64}", stamp or ""):
        raise SnapshotError("适配版本摘要无效")
    return marker.parent / "adapter-releases" / stamp


def verify(folder, stamp):
    if not folder.is_dir() or folder.resolve()!=folder.absolute() or revision(folder, strict=True) != stamp:
        raise SnapshotError("已发布快照与版本摘要不符")


def stage(root, marker, stamp):
    dest = location(marker, stamp)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        verify(dest, stamp)
        return dest
    with tempfile.TemporaryDirectory(prefix=".stage-", dir=dest.parent) as temporary:
        candidate = Path(temporary)/"source"
        for origin in members(root):
            check_path(origin, root)
            target = candidate / origin.relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(origin, target)
        verify(candidate, stamp)
        try:
            candidate.rename(dest)
        except OSError:
            if not dest.is_dir():
                raise
    verify(dest, stamp)
    return dest


def activate(root, marker, stamp):
    path = stage(root, marker, stamp)
    if revision(root) != stamp:
        raise SnapshotError("源码在版本签发期间发生变化，保留原标记")
    point_to(marker, stamp)
    return path


def point_to(marker, stamp):
    """只能恢复已经保存且内容仍符合摘要的版本。"""
    verify(location(marker, stamp), stamp)
    with tempfile.NamedTemporaryFile("w", encoding="ascii", dir=marker.parent, delete=False) as stream:
        stream.write(stamp+"\n")
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(stream.name, marker)
    finally:
        Path(stream.name).unlink(missing_ok=True)
