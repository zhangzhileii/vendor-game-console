"""把本机 game 原件目录导出为可移交的 ZIP，保留空目录与隐藏文件。"""
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
from uuid import uuid4
import zipfile


def emit(**data):
    print(json.dumps(data, ensure_ascii=True), flush=True)


def choose_directory():
    try:
        from tkinter import Tk, filedialog
        window = Tk()
        try:
            window.withdraw()
            window.attributes('-topmost', True)
            return filedialog.askdirectory(parent=window, mustexist=True, title='选择 game 压缩包保存目录')
        finally:
            window.destroy()
    except Exception as error:
        raise ValueError('无法打开文件夹选择窗口，请在工作台直接输入保存目录。') from error


def inventory(root):
    entries = {}

    def visit(path):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('原件目录包含链接，无法确认导出范围：' + str(path))
        directory = stat.S_ISDIR(info.st_mode)
        if not directory and not stat.S_ISREG(info.st_mode):
            raise ValueError('无法导出特殊文件：' + str(path))
        entries[path.relative_to(root)] = (directory, info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino)
        if directory:
            for child in path.iterdir():
                visit(child)

    visit(root)
    return entries


def export(source, prefix, destination, device, report=emit):
    source = Path(source)
    if not source.is_dir():
        raise ValueError('本机还没有可导出的 game 原件目录。')
    target = Path(destination)
    if not target.is_absolute() or not target.is_dir():
        raise ValueError('请选择已存在的文件夹，或输入它的完整路径。')
    target = target.resolve()
    if target.is_relative_to(source.resolve()):
        raise ValueError('保存目录必须在原件目录以外。')
    entries = inventory(source)
    total = sum(1 for item in entries.values() if not item[0])
    size = sum(item[1] for item in entries.values() if not item[0])
    name = re.sub(r'[^\w.-]', '_', device)[:32] or '本机'
    final = target / ('game-' + name + '-' + time.strftime('%Y%m%d-%H%M%S') + '-' + uuid4().hex[:8] + '.zip')
    done = written = 0
    last = time.monotonic()
    report(state='writing', total=total, files=0, totalBytes=size, bytes=0)
    with tempfile.NamedTemporaryFile(dir=target, prefix='.game-export-', suffix='.part', delete=False) as temp:
        partial = Path(temp.name)
    try:
        with zipfile.ZipFile(partial, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=1,
                             allowZip64=True, strict_timestamps=False) as archive:
            for relative, (directory, length, *_rest) in entries.items():
                archive.write(source / relative, (Path(prefix) / relative).as_posix())
                if not directory:
                    written += length
                    done += 1
                if time.monotonic() - last >= 0.6:
                    report(state='writing', total=total, files=done, totalBytes=size, bytes=written)
                    last = time.monotonic()
        report(state='checking', total=total, files=done)
        if inventory(source) != entries:
            raise ValueError('压缩期间原件发生变化，请在本次录制保存后重新导出。')
        zip_size = partial.stat().st_size
        if os.name == 'nt':
            os.rename(partial, final)  # Windows 在同名目标已存在时拒绝覆盖。
        else:
            os.link(partial, final)
        return dict(state='done', path=str(final), files=done, zipBytes=zip_size)
    finally:
        partial.unlink(missing_ok=True)


if __name__ == '__main__':
    try:
        args = json.load(sys.stdin)
        destination = args['destination'] or choose_directory()
        if destination:
            emit(state='scanning')
            emit(**export(args['source'], args['prefix'], destination, args['device']))
        else:
            emit(state='cancelled')
    except (ValueError, OSError, zipfile.BadZipFile, RuntimeError) as error:
        emit(state='failed', message=str(error))
        sys.exit(1)
