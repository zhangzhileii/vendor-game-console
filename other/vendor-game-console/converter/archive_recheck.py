"""归档后独立运行。只写 instance/archive-recheck，永不提交正式转换、合入、补抓或发布。"""
import argparse
from collections import Counter
from contextlib import contextmanager, redirect_stdout
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"recorder"))
import fp_adapter_snapshot as snapshots
from fp_game_paths import archive_directories
import run
import incremental
import product_store as store
from archive_inputs import digest, fingerprint, key, panels, target, wallet_inventory, wallets
from emitter import ENGINE_MODULES, write_engine, write_profile
from engine_registry import REGISTRY, engine_sources
from reader import _file_bytes, MAX_INDEX

SCHEMA = 1
# 自动任务从已验证快照执行，用户继续编辑源码不会改变正在复算的引擎。
WORKSPACE = Path(os.environ.get("FP_RECHECK_WORKSPACE",ROOT)).resolve()
MARKER = WORKSPACE/"instance/worklist/verified-adapter-revision.txt"
LIMITS = dict(browser="not_run", final_package="not_run", full_verification="not_assessed",
              publication_ready=False, original_probability_verified=False)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def exclusive(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder/"worker.lock").open("a+b") as f:
        if not f.tell():
            f.write(b"0")
            f.flush()
        f.seek(0)
        if os.name=="nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield


def adapter(verified):
    stamp = snapshots.revision(ROOT)
    if verified:
        if MARKER.read_text("ascii").strip()!=stamp:
            raise RuntimeError("运行版本与已测试适配版本不一致，等待下一轮复验")
        snapshots.verify(snapshots.location(MARKER, stamp), stamp)
    return stamp


def clean(value):
    # 界面和诊断文件只保留短原因，不显示原始 URL、参数、凭据、绝对路径或长标识。
    text = re.sub(r"(?i)(?:https?://|wss?://|[a-z]:[\\/]|/)[^\s，。；]*", "〔路径已省略〕", str(value))
    text = re.sub(r"(?i)(?:token|password|cookie|authorization|secret|session|key)\b.*", "〔已省略〕", text)
    return re.sub(r"[a-zA-Z0-9_=-]{25,}", "〔标识已省略〕", text)[:220]


def reason(exc):
    if isinstance(exc, run.CaptureGap):
        return "check_capture"
    if isinstance(exc, (run.RuleGap, incremental.MergeConflict)):
        return "needs_adapter"
    return {"needs_capture":"check_capture", "needs_adapter":"needs_adapter"}.get(getattr(exc,"kind",None), "error")


def deep(root, folder, game, data, scope, scratch):
    """和正式转换调用同一条同版选择、合并、建模、独立留出及历史复算路径。"""
    if not scope or scope not in data["scopes"]:
        raise ValueError("缺少可独立核验的原票")
    diagnosis = {}
    args = SimpleNamespace(source=folder, revision=data["archive"], game=game, output=root/"completed",
                           origin_family=scope, job="archive-recheck", wallet=wallets(root), stage_only=True)
    state, message = "recalculated", "本次规则及适用的历史样本已复算。仍须逐项验收。"
    try:
        with tempfile.TemporaryDirectory(dir=scratch, prefix="check-") as tmp, redirect_stdout(io.StringIO()):
            run.convert(args, Path(tmp), diagnosis, recheck_only=True)
            if diagnosis["checks"].get("typescript")!="passed" or diagnosis["audit"]["typescript"].get("passed") is not True:
                raise ValueError("缺少本次 TypeScript 复算结果")
            if diagnosis["parent_hash"] != (data["parent"][0][0] if data["parent"] else None):
                raise ValueError("复算期间父版本变化")
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, subprocess.SubprocessError) as exc:
        state = reason(exc)
        message = clean(exc) if isinstance(exc, ValueError) else "运行异常 "+type(exc).__name__
    audit = diagnosis.get("audit") or {}
    gaps = [clean(v) for v in dict.fromkeys(diagnosis.get("preflight_gaps",[]) + audit.get("gaps",[]))][:5]
    wallet = audit.get("source_wallet") or {}
    if "暂时无法读取" in str(wallet.get("reason")):
        state, message = "error", "钱包暂时无法读取，稍后复验"
    return dict(**LIMITS, state=state, message=message, gaps=gaps, phase=diagnosis.get("phase","archive"),
                wallet_failed=wallet.get("status")=="failed",
                family=audit.get("matched_family"), decoded=diagnosis.get("coverage",{}).get("decoded_steps"),
                holdout=(audit.get("typescript") or {}).get("holdout"), compared=(audit.get("typescript") or {}).get("compared"),
                wallet={k:wallet[k] for k in ("status","expected","matched","missing") if k in wallet},
                regressions=(diagnosis.get("incremental") or {}).get("regressions",[]),
                paytable=any(r.get("paytable") for r in diagnosis.get("rule_sources",[])))


def replay(root, game, scratch):
    """已有成品独立回归。用原成品配置和新版模板，不将旧样本计作新留出。"""
    old = incremental.snapshot(root/"completed",dict(id=game,brand="PG",externalId=game[4:]))
    if not old or incremental.SAMPLES not in old["files"]:
        return dict(state="no_samples")
    model = incremental.config(old)
    if not model or not incremental.sample_group(old):
        return dict(state="no_samples")
    if ENGINE_MODULES.get(model.get("family")) != model.get("implementation"):
        raise run.RuleGap("历史配置与已登记机制不一致")
    report = dict(regressions=[])
    with tempfile.TemporaryDirectory(dir=scratch,prefix="replay-") as tmp:
        product = Path(tmp)
        code = model["game_id"]
        write_engine(product,model,code,[])
        profile = incremental.doc(old,"instance/service.json")
        write_profile(product,code,model["title"],profile["capture"]["externalId"],model)
        incremental.verify_previous(old,product,report,dict(steps=[],split=0))
    groups = report["regressions"]
    if not groups:
        raise run.RuleGap("没有可核验的历史样本组")
    return dict(state="replayed",parent=old["hash"],family=model["family"],groups=groups,
                steps=sum(g["steps"] for g in groups),new_holdout=0)


def cache_file(cache, kind, identity):
    return cache/kind/(key(dict(schema=SCHEMA,**identity))+".json")


def get_cached(file, identity, force):
    if not force and file.is_file():
        try:
            record = store.read(file)
            # JSON 将父版本元组读成列表。使用同一规范序列化比较，防止有成品的游戏永久失配。
            if key(record["identity"])==key(dict(schema=SCHEMA,**identity)) and record["digest"]==key(record["result"]):
                result = record["result"]
                if result.get("state")!="error" or time.time()-record["created"]<900:
                    return result
        except (KeyError, TypeError, ValueError, OSError):
            pass
    return None


def compute(cache, kind, identity, fn, stable, *, force=False):
    """写前复查。即使命中历史记录也不会写正式队列，旧证据永不升格。"""
    path = cache_file(cache,kind,identity)
    cached = get_cached(path,identity,force)
    if cached is not None:
        return dict(cached, reused=True)
    start = time.monotonic()
    try:
        result = fn()
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        result = dict(state=reason(exc),message=clean(exc) if isinstance(exc, ValueError) else type(exc).__name__)
    if not stable():
        return dict(state="changed",message="复验期间输入变化，丢弃结果并等待新修订",reused=False)
    result.update(checked=now(),seconds=round(time.monotonic()-start,3))
    path.parent.mkdir(exist_ok=True,parents=True)
    store.write(path,dict(identity=dict(schema=SCHEMA,**identity),result=result,digest=key(result),created=time.time()))
    return dict(result,reused=False)


def parser_key():
    lib = ROOT/"converter/lib"
    return key([store.digest(p) for p in (ROOT/"converter/archive_inputs.py",lib/"reader.py",lib/"compile_engine.py",
               lib/"paytable_layouts.py",lib/"count_prize.py",lib/"wings_of_iguazu.py")])


def replay_key(root, external):
    # 其他引擎的模板改动无需重跑本款历史。无法确定依赖时退回全量指纹。
    templates = ROOT/"converter/lib/typescript"
    try:
        folder, = (root/"completed/FP").glob("PG-"+external+"-*")
        profile = store.read(folder/"instance/service.json")
        code = profile["id"]
        if not re.fullmatch(r"[a-z0-9-]+",code):
            raise ValueError
        name = store.read(folder/"instance/config"/(code+".json"))["implementation"]
        sources = engine_sources(templates,name)
        paths = [ROOT/"converter/incremental.py", ROOT/"converter/product_store.py",
                 templates.parent/"emitter.py",templates.parent/"engine_registry.py",templates/"verify-rules.mjs",
                 templates/"verify-battle.mjs"]
        return key([REGISTRY[name],sources,[store.digest(p) for p in paths]])
    except (OSError,ValueError,KeyError,TypeError):
        return snapshots.revision(ROOT)



def next_action(results):
    """按所有原票列出下一动作。某次没有 Spin，不能推断整款缺少 Spin。"""
    states = {r["state"] for r in results}
    if states & {"error","changed"}:
        return "error" if "error" in states else "changed"
    if "recalculated" in states:
        return "recalculated" if len(states)==1 else "partial"
    if "needs_adapter" in states:
        return "needs_adapter"
    if "running" in states:
        return "running"
    if "queued" in states:
        return "review_sources" if "check_capture" in states else "queued"
    return "check_capture"


def blockers(rows):
    """合并同阶段、同机制、同原因的开发待办，保留每一款的原票及各自验收。"""
    groups = {}
    for row in rows:
        for result in row["results"]:
            if result["state"]!="needs_adapter":
                continue
            detail = next(iter(result.get("gaps",[])),result.get("message",""))
            # 只合并完全一致的原因，不因游戏名相似自动套用规则。
            group = (result.get("phase"), result.get("family"), detail)
            groups.setdefault(group,set()).add(row["game"])
    return sorted([dict(phase=k[0],family=k[1],reason=k[2],games=sorted(v)) for k,v in groups.items() if len(v)>1],
                  key=lambda g:(-len(g["games"]),g["reason"]))


def scan(args, root=WORKSPACE):
    state = args.state
    cache = state/"cache"
    scratch = state/"scratch"
    scratch.mkdir(exist_ok=True)
    stamp = adapter(args.verified)
    parser = parser_key()
    started = time.monotonic()
    report = dict(schema=SCHEMA, adapter=stamp, verified_adapter=args.verified, started=now(),
                  status="indexing", rows=[], errors=[], **LIMITS)
    # 新一轮扫描期间保留上一轮整表，避免每次轮询把仍在看的报告清空。
    existing = state/"status.json"
    previous_report = {}
    if existing.is_file():
        try:
            previous_report = store.read(existing)
        except (ValueError,OSError):
            pass
    def publish():
        if (report["status"]=="indexing" and previous_report.get("adapter")==stamp
                and previous_report.get("rows") and previous_report.get("status")!="paused"):
            store.write(existing,dict(previous_report,status="indexing",scanned=len(report["rows"]),scan_started=report["started"]))
            return
        for entry in report["rows"]:
            if entry["results"] and not entry.get("message"):
                entry["state"]=next_action(entry["results"])
        report["groups"]=blockers(report["rows"])
        report.update(updated=now(), elapsed=round(time.monotonic()-started,3),
                      totals=dict(Counter(r["state"] for r in report["rows"])))
        store.write(state/"status.json",report)
    def same_adapter():
        if args.verified:
            if MARKER.read_text("ascii").strip()!=stamp:
                return False
            snapshots.verify(snapshots.location(MARKER,stamp),stamp)
            if ROOT==snapshots.location(MARKER,stamp):
                return True
        return snapshots.revision(ROOT)==stamp
    publish()
    todo, seen = [], set()
    inventory = wallet_inventory(root)
    for folder in sorted(f for f in archive_directories(root/"game/fp") if f.name.startswith("PG-")):
        row = None
        try:
            raw = _file_bytes(folder/"manifest.json",MAX_INDEX)
            rev = digest(raw)
            hint = cache/"identity"/(rev+".json")
            if hint.is_file():
                game,name = target(dict(target_game=store.read(hint)))
            else:
                doc = json.loads(raw)
                game,name = target(doc)
                hint.parent.mkdir(exist_ok=True,parents=True)
                store.write(hint,dict(site=game,brand="PG",externalId=game[4:],zh=name))
                del doc
            if args.game and game not in args.game:
                continue
            if game in seen:
                raise ValueError("重复归档身份，暂停该款")
            seen.add(game)
            data = fingerprint(root,folder,game,manifest=raw,inventory=inventory)
            del raw
            if data["archive"]!=rev:
                raise ValueError("读取中归档修订变化")
            row = dict(game=game,name=name,archive=rev,state="queued",scopes=len(data["scopes"]),results=[])
            report["rows"].append(row)
            def unchanged():
                return fingerprint(root,folder,game)==data and same_adapter()
            entry = compute(cache,"panels",dict(game=game,archive=rev,objects=data["objects"],parser=parser),
                            lambda:panels(folder,rev),unchanged,force=args.force)
            row["index"] = entry
            if entry.get("game")!=game:
                row.update(state=entry.get("state","error"),message=entry.get("message","归档身份或索引异常"))
                continue
            if not args.index_only and data["parent"]:
                row["history"] = compute(cache,"history",dict(game=game,parent=data["parent"],engine=replay_key(root,game[4:])),
                                          lambda:replay(root,game,scratch),unchanged,force=args.force)
            if args.index_only or args.replay_only:
                row["state"]="indexed"
            elif not data["scopes"]:
                row.update(state="unscoped",message="无可归属的已归档原票，仅保留原件索引")
            else:
                for pos,scope in enumerate(data["scopes"]):
                    identity = dict(game=game,adapter=stamp,inputs=data,scope=scope)
                    previous = get_cached(cache_file(cache,"deep",identity),identity,args.force)
                    item = dict(scope=key(scope)[:12],state="queued")
                    row["results"].append(item)
                    if previous is not None:
                        item.update(previous,reused=True)
                    else:
                        # 先让每款已确认步数最多的原票都有结论，再逐票回溯。原票间只共享已核准的同版静态资源。
                        priority = (pos,not any(r.get("kind")=="parsed" for r in entry.get("panels",[])),
                                    bool(data["parent"]),game)
                        todo.append((priority,folder,row,item,identity))
            if len(report["rows"])%5==0:
                publish()
        except (ValueError,TypeError,KeyError,OSError,sqlite3.Error) as exc:
            if row is not None:
                row.update(state="error",message="索引未完成，将重试")
            report["errors"].append(dict(folder=clean(folder.name),message=clean(exc) if isinstance(exc,ValueError) else type(exc).__name__))
    if args.game and set(args.game)-seen:
        report["errors"].append(dict(message="指定游戏没有可读归档"))
    for err in report["errors"]:
        if "重复归档身份" in err["message"]:
            raise ValueError("有重复游戏目录，需核对后重试")
    report["status"]="checking"
    for index,(_,folder,row,item,identity) in enumerate(sorted(todo,key=lambda t:t[0])):
        if args.limit and index>=args.limit:
            break
        if not same_adapter():
            raise RuntimeError("适配版本已更新，等待下一轮重新读取")
        data,game,scope = identity["inputs"],row["game"],identity["scope"]
        # 长队列中可能已经出现新回执或新归档，避免对过期输入继续做昂贵的复算。
        try:
            if fingerprint(root,folder,game)!=data:
                item.update(state="changed",message="排队期间输入已变化，等待重新读取")
                continue
        except (ValueError,OSError,sqlite3.Error):
            item.update(state="error",message="排队后无法再次核对输入，等待重试")
            continue
        item.update(state="running")
        publish()
        def stable():
            return same_adapter() and fingerprint(root,folder,game)==data
        try:
            result = compute(cache,"deep",identity,lambda:deep(root,folder,game,data,scope,scratch),stable,force=args.force)
        except (ValueError,OSError,sqlite3.Error) as exc:
            result = dict(state="error",message=type(exc).__name__)
        item.update(result)
        publish()
    if not same_adapter():
        raise RuntimeError("适配版本已更新，等待重新复验")
    report["status"]="idle"
    report["remaining"]=sum(i["state"] in ("queued","changed") for r in report["rows"] for i in r["results"])
    publish()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verified",action="store_true",help="仅在源码与已测试快照一致时运行")
    parser.add_argument("--state",type=Path,help="本地复验记录目录")
    parser.add_argument("--game",action="append",help="限定游戏，例如 tes-48，可多次指定")
    parser.add_argument("--limit",type=int,default=0,help="本轮最多新增复算的原票数，0 表示全部")
    parser.add_argument("--force",action="store_true",help="忽略缓存重新执行")
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--index-only",action="store_true")
    mode.add_argument("--replay-only",action="store_true")
    args=parser.parse_args()
    live=WORKSPACE/"instance/archive-recheck"
    standard=args.verified and not (args.game or args.index_only or args.replay_only)
    args.state=(args.state or (live if standard else WORKSPACE/"instance/archive-recheck-local")).resolve()
    if args.state==live and not standard:
        parser.error("局部验证不能替换工作台全库报告")
    try:
        with exclusive(args.state):
            try:
                report=scan(args)
            except Exception as exc:
                message=str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__
                store.write(args.state/"status.json",dict(schema=SCHEMA,status="paused",updated=now(),rows=[],
                            errors=[dict(message=clean(message))],**LIMITS))
                raise
            print(json.dumps({k:report[k] for k in ("status","totals","remaining","elapsed","errors")},ensure_ascii=False))
            return 1 if report["errors"] else 0
    except (BlockingIOError,PermissionError):
        print("复验目录正被使用或不可写")
        return 2


if __name__=="__main__":
    sys.exit(main())
