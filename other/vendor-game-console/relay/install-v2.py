"""仅在 GTT 托管实例更新独立 gtt-capture 单元，保留旧源码和账本。"""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
from urllib.request import urlopen

unit = "gtt-capture.service"
root = Path("/opt/gtt-capture")
stage = Path(__file__).resolve().parent
files = ("service.mjs", "catalog.mjs", "coordination.mjs", "release-offline.mjs", "game-identities.json")
old_hash = {"service.mjs": "9078c0a794897742da8205906068d6fcce71762666749f66e8ee69fd8ec942d0",
            "catalog.mjs": "9c32349fbd99bd44d697133805a4ad9e40fe3dd8e72a573a96e6317c10133b85"}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def system(*args):
    return subprocess.check_output(["systemctl", *args], text=True).strip()


def health(url):
    with urlopen(url, timeout=3) as response:
        value = json.load(response)
    require(value.get("service") == "tes-relay", "监听服务身份不匹配")
    return value["version"]


def source(db):
    return sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)


def copy_database(src, dest):
    with source(src) as a, sqlite3.connect(dest) as b:
        a.backup(b)
        require(b.execute("PRAGMA quick_check").fetchone()[0] == "ok", "数据库备份未通过完整性检查")


def verified_routes(db, backup):
    with source(db) as con:
        con.execute("ATTACH DATABASE ? AS before_upgrade", (backup.as_uri() + "?mode=ro",))
        for table in ("binding", "route"):
            missing = con.execute(f"SELECT 1 FROM (SELECT * FROM before_upgrade.{table} EXCEPT SELECT * FROM main.{table}) LIMIT 1").fetchone()
            require(not missing, "原绑定或回调路由发生变化，须核对备份")


def install():
    os.umask(0o077)
    require(system("show", unit, "-p", "WorkingDirectory", "--value") == str(root), "独立服务工作目录不匹配")
    pid = int(system("show", unit, "-p", "MainPID", "--value"))
    proc = Path("/proc") / str(pid)
    require(pid > 1 and (proc / "cwd").resolve() == root, "运行进程目录不匹配")
    created = (proc / "stat").read_text().split(") ", 1)[1].split()[19]
    args = (proc / "cmdline").read_bytes().split(b"\0")
    require(str(root / "service.mjs").encode() in args, "运行入口不匹配")
    config = json.loads(Path("/etc/gtt-capture/config.json").read_text())
    db = Path(config["database"])
    require(db == Path("/var/lib/gtt-capture/routes.sqlite") and db.is_file(), "中继数据库路径不匹配")
    host = config.get("listen") or "127.0.0.1"
    require(ipaddress.IPv4Address(host).is_private, "中继监听地址不匹配")
    url = f"http://{host}:19120/health"
    version = health(url)
    if version == 2 and all((root / f).read_bytes() == (stage / f).read_bytes() for f in files):
        print("GTT 独立中继已运行本次版本")
        return
    require(version == 1, "当前不是可升级的 v1 基线")
    for name, expected in old_hash.items():
        digest = hashlib.sha256((root / name).read_text(encoding="utf-8-sig").strip().encode()).hexdigest()
        require(digest == expected, f"{name} 与核对过的 v1 源码有差异，保留运行实例")
    for name in files[2:]:
        require(not (root / name).exists(), f"{name} 已存在，请先核对现场修改")
    for name in files:
        if name.endswith(".mjs"):
            subprocess.run(["/usr/bin/node", "--check", str(stage / name)], check=True)
    with source(db) as con:
        require(con.execute("PRAGMA user_version").fetchone()[0] == 1, "中继库版本不匹配")
        before = con.execute("SELECT count(*) FROM route").fetchone()
        require(con.execute("SELECT count(*) FROM presence WHERE until_ms>?", (int(time.time()*1000),)).fetchone()[0] <= 1,
                "有多台设备在线，先保存各机窗口并协调切换时间")
    # 在副本上使用实际配置和 Node 版本预演迁移，配置内容不写入交付包或日志。
    rehearsal = stage / "rehearsal.sqlite"
    copy_database(db, rehearsal)
    subprocess.run(["/usr/bin/node", "--input-type=module", "-e",
        "import {readFileSync} from 'node:fs';import {createRelay} from './service.mjs';"
        "const config=JSON.parse(readFileSync('/etc/gtt-capture/config.json'));"
        "createRelay({...config,database:'rehearsal.sqlite'}).close();"], cwd=stage, check=True)
    verified_routes(rehearsal, db)
    time.sleep(10)
    with source(db) as con:
        require(con.execute("SELECT count(*) FROM route").fetchone() == before, "期间出现新签发或回调路由，保留原服务")
    require(int(system("show", unit, "-p", "MainPID", "--value")) == pid and
            (proc / "stat").read_text().split(") ", 1)[1].split()[19] == created, "运行实例已改变")
    for name in old_hash:
        shutil.copy2(root / name, stage / ("v1-" + name))
    system("stop", unit)
    backup = stage / "routes-before.sqlite"
    installed = False
    backup_ready = False
    try:
        copy_database(db, backup)
        backup_ready = True
        for name in files:
            dest = root / ("." + name + "." + stage.name)
            shutil.copyfile(stage / name, dest)
            dest.chmod(0o644)
            dest.replace(root / name)
        system("start", unit)
        for _ in range(25):
            try:
                if health(url) == 2:
                    installed = True
                    break
            except (OSError, ValueError):
                pass
            time.sleep(0.3)
        require(installed, "新中继没有返回 v2 健康检查")
        verified_routes(db, backup)
        print("中继 v2 已启动，旧绑定和回调路由已核对。备份目录", stage)
    except Exception:
        if installed:
            print("已启动 v2，保留实时账本。升级备份位于", stage, file=sys.stderr)
            raise
        system("stop", unit)
        if backup_ready:
            with source(db) as con:
                con.execute("ATTACH DATABASE ? AS previous", (backup.as_uri() + "?mode=ro",))
                for table in ("route", "binding"):
                    for left,right in (("main","previous"),("previous","main")):
                        require(not con.execute(f"SELECT 1 FROM (SELECT * FROM {left}.{table} EXCEPT SELECT * FROM {right}.{table}) LIMIT 1").fetchone(),
                                "切换期间产生了业务写入，保留数据库等待人工核对")
                for table in ("device_profile","game_claim","claim_operation","legacy_game","claim_release_audit"):
                    if con.execute("SELECT 1 FROM sqlite_master WHERE name=?",(table,)).fetchone():
                        require(not con.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone(), "已有 v2 操作记录，保留账本等待核对")
            copy_database(backup, db)
        for name in old_hash:
            shutil.copy2(stage / ("v1-" + name), root / name)
        for name in files[2:]:
            if (root / name).is_file() and (root / name).read_bytes() == (stage / name).read_bytes():
                (root / name).rename(stage / ("rolled-back-" + name))
        system("start", unit)
        print("已重新启动原中继，保留升级备份", stage, file=sys.stderr)
        raise


if __name__ == "__main__":
    install()
