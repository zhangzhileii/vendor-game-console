"""录制总窗口优先使用本机 Chrome，包括仅为当前用户安装的版本。"""
import os
from pathlib import Path


def registered_paths(name):
    if os.name == 'nt':
        import winreg
        key = rf'Software\Microsoft\Windows\CurrentVersion\App Paths\{name}'
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as entry:
                        value, _ = winreg.QueryValueEx(entry, None)
                    path = Path(os.path.expandvars(value.strip('"')))
                    if path.is_absolute() and path.name.lower() == name:
                        yield path
                except OSError:
                    continue


def installed_browser():
    for executable in ('Google/Chrome/Application/chrome.exe', 'Microsoft/Edge/Application/msedge.exe'):
        for path in registered_paths(Path(executable).name):
            if path.is_file():
                return path
        for key in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
            base = os.environ.get(key)
            if base:
                path = Path(base) / executable
                if path.is_file():
                    return path
    return None


if __name__ == '__main__':
    print(installed_browser() or '')
