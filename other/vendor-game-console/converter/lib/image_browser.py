from urllib.parse import urlsplit
import os
from pathlib import Path

def _domain_parameter(origin):
    """从公开索引中的域名生成 PG 的启动地址字段。"""
    host = urlsplit(origin).netloc
    shift = 3
    return f"{shift:02d}" + "".join(chr((ord(c) - 97 + shift) % 26 + 97)
                                     if "a" <= c <= "z" else "=" if c == "." else c for c in host)
def open_browser(pw):
    for base, suffix in (("ProgramFiles(x86)", "Microsoft/Edge/Application/msedge.exe"), ("ProgramFiles", "Google/Chrome/Application/chrome.exe")):
        executable = Path(os.environ.get(base, ".")) / suffix
        if executable.is_file():
            return pw.chromium.launch(executable_path=str(executable), headless=True)
    return pw.chromium.launch(headless=True)
