"""工作台归档复验的只读输入。索引不跨批拼表，也不授予任何验收资格。"""
from collections import defaultdict
from contextlib import closing
from itertools import groupby
import hashlib
import json
import os
import re
import sqlite3
import stat
from urllib.parse import urlsplit

import product_store as store
from compile_engine import read_rules
from reader import _body_path, _file_bytes, MAX_INDEX


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def key(value):
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def tree(folder, skip=()):
    """Windows 枚举同时返回文件属性。仅用于判断是否重排任务，正式验收总是重新读取正文。"""
    entries = []
    def visit(path, rel):
        with os.scandir(path) as files:
            for file in files:
                name = rel + file.name
                if name in skip:
                    continue
                info = file.stat(follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise ValueError("复验目录含外部链接")
                if file.is_dir(follow_symlinks=False):
                    visit(file.path, name + "/")
                else:
                    entries.append((name, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
    visit(store.local(folder), "")
    return key(sorted(entries))


def query(file, sql, args):
    with closing(sqlite3.connect(file.as_uri()+"?mode=ro", uri=True, timeout=3)) as db:
        db.execute("PRAGMA query_only=ON")
        return db.execute(sql, args).fetchall()


def scope_rows(root, game):
    return query(root/"instance/worklist/worklist.sqlite", """
        SELECT q.sequence,q.batch_id,coalesce(q.family,q.batch_id),q.phase,
               s.window_id,s.source_id,r.batch_id,r.closed,r.archived,r.confirmed
        FROM queue_items q LEFT JOIN queue_slots s ON q.batch_id=s.batch_id
        LEFT JOIN spin_runs r ON r.window_id=s.window_id AND r.game_id=q.game_id
        WHERE q.game_id=? ORDER BY q.sequence DESC,s.window_id,r.batch_id""", (game,))


def families(rows):
    # 各原票独立挑选启动和回合。无归属时禁止用混合的全量回合充当验算输入。
    # 已确认步数只用于安排顺序。优先检查留有较多实际回合的原票，同数时保留新票优先。
    counts = {}
    for row in rows:
        if row[3] != "removed" and row[6] and row[7] and row[8]:
            counts[row[2]] = counts.get(row[2],0) + int(row[9] or 0)
    return sorted(counts,key=counts.get,reverse=True)


def wallets(root):
    base = root / "instance"
    numbered = sorted(p for p in base.glob("wallet-sds_fp_*")
                      if re.fullmatch(r"wallet-sds_fp_(normal_(0[1-9]|10)|demo_0[1-5])", p.name))
    return [folder/"tes-test-wallet.sqlite" for folder in [base/"wallet", base/"wallet-demo", *numbered]]


def wallet_inventory(root, external=None):
    """每次全库扫描只顺读每个钱包库一次。结束复核仍独立读取本款最新回执。"""
    databases = []
    where, args = ("", ()) if external is None else (" WHERE game_id=?", (external,))
    for file in wallets(root):
        if not file.is_file():
            databases.append(None)
            continue
        with closing(sqlite3.connect(file.as_uri()+"?mode=ro",uri=True,timeout=3)) as db:
            db.execute("BEGIN")
            owners = defaultdict(list)
            for game,window,player in db.execute("SELECT game_id,window_id,player_name FROM wallets"+where+" ORDER BY 1,2,3",args):
                owners[game].append((window,player))
            rows = db.execute("""SELECT game_id,player_name,bet_id,parent_bet_id,bet_units,win_units,balance_after
                FROM receipts"""+where+" ORDER BY 1,2,3,4,5,6,7",args)
            hashes = {}
            for game,group in groupby(rows,key=lambda r:r[0]):
                hashes[game] = key([owners.pop(game,[]),[r[1:] for r in group]])
            hashes.update({game:key([entries,[]]) for game,entries in owners.items()})
            databases.append(hashes)
    empty = key([[],[]])
    return lambda game:key([None if db is None else db.get(game,empty) for db in databases])


def wallet_key(root,external):
    return wallet_inventory(root,external)(external)


def parent_key(root, external):
    completed = root/"completed"
    history = store.history(completed)
    if (history/"pending.json").exists():
        raise ValueError("上次成品合入尚待确认")
    values = []
    for path in sorted((completed/"FP").glob("PG-"+external+"-*")):
        store.local(path)
        item = store.describe(path)
        if item["game"]["id"] != "tes-"+external:
            raise ValueError("当前成品身份冲突")
        values.append((item["hash"], tree(path, ("instance/data", "instance/logs"))))
    if len(values)>1:
        raise ValueError("同一游戏有多个成品目录")
    return values


def fingerprint(root, folder, game, *, manifest=None, inventory=None):
    external = game.removeprefix("tes-")
    if not re.fullmatch(r"[1-9][0-9]{0,9}", external):
        raise ValueError("归档身份无效")
    source = manifest if manifest is not None else _file_bytes(folder/"manifest.json", MAX_INDEX)
    scopes = scope_rows(root, game)
    return dict(archive=digest(source), objects=tree(folder/"bodies"), lineage=key(scopes),
                scopes=families(scopes), wallet=inventory(external) if inventory else wallet_key(root, external),
                parent=parent_key(root, external))


def target(doc):
    game = doc["target_game"]
    external = str(game["externalId"])
    if game.get("brand") != "PG" or game.get("site") != "tes-"+external or not re.fullmatch(r"[1-9][0-9]{0,9}", external):
        raise ValueError("清单与 PG 归档身份不符")
    return game["site"], game.get("zh") or game.get("name") or game["site"]


def panels(folder, revision):
    """按单个响应建立结构索引。只提示归档中已有原件，版本筛选留给正式读取器。"""
    raw = _file_bytes(folder/"manifest.json", MAX_INDEX)
    if digest(raw) != revision:
        raise ValueError("建索引时归档修订发生变化")
    doc = json.loads(raw)
    game, name = target(doc)
    seen, records, errors = set(), [], 0
    for row in doc["rows"]:
        if row.get("method")!="GET" or row.get("status")!=200 or not row.get("body"):
            continue
        path = urlsplit(row["url"]).path
        if not path.lower().endswith(".json") and "json" not in str(row.get("mime")).lower():
            continue
        sha = row.get("sha256")
        if sha in seen or row.get("size", 0) >= 512000:
            continue
        try:
            file = _body_path(folder, row["body"])
            body = _file_bytes(file, 512000)
            if digest(body) != sha:
                raise ValueError("原件摘要不符")
            seen.add(sha)
            if b"segment_content" not in body:
                continue
            # 不混用目录。仅以原路径的数字游戏目录为结构解释上下文。
            prefix = re.match(r"^/([1-9][0-9]*)/", path)
            if not prefix or not path.endswith(".json"):
                records.append(dict(sha256=sha, kind="unmapped"))
                continue
            asset = dict(path=path, file=row["body"], source_sha256=sha, output_bytes=len(body))
            entry = dict(path="/"+prefix[1]+"/index.html")
            tables, _, refs = read_rules(folder, dict(entry=entry, assets=[asset]))
            refs = [r for r in refs if r.get("raw_symbol_sections") or r.get("paytable")]
            records.append(dict(sha256=sha, kind="parsed" if any(r.get("paytable") for r in refs) else "unresolved",
                                counts=sum(map(len,tables)), scalars=sum(len(v) for r in refs for v in r.get("scalar_symbol_values",[])),
                                lines=sum(len(v.get("labels",[])) for r in refs for v in r.get("layouts",[])),
                                features=sum(len(v.get("features",[])) for r in refs for v in r.get("layouts",[])),
                                descriptions=sum(len(v.get("descriptions",[])) for r in refs for v in r.get("layouts",[]))))
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError):
            errors += 1
    return dict(game=game, name=name, panels=records, errors=errors,
                sessions=len(doc.get("fp_archive",{}).get("sessions",[])))
