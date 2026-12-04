import json, re, shutil, subprocess, zlib
from pathlib import Path
from uuid import uuid4
from ways_engine import RuleGap

from engine_registry import ENGINE_MODULES, REGISTRY, engine_sources

def save(file, data):
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name("." + file.name + "-" + uuid4().hex)
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf8")
        temporary.replace(file)
    finally:
        temporary.unlink(missing_ok=True)

def identity(bundle, manifest, batches):
    slug = bundle.get("bootstrap_game", "")
    if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9]+(?:-+[a-z0-9]+)*", slug) or len(slug) > 80:
        raise ValueError("抓取缺少可核验的平台游戏代码")
    match = re.fullmatch(r"/([1-9][0-9]{0,9})/index\.html", manifest["entry"]["path"])
    if not match:
        raise ValueError("原版入口缺少可核验的厂商游戏编号")
    gid = int(match[1])
    targets = [b["target_game"] for b in batches if b.get("target_game")]
    if any(t.get("brand") and str(t["brand"]).upper() != "PG" for t in targets):
        raise ValueError("抓取目标的厂商代码与已识别的 PG 协议不一致")
    if any(str(t["externalId"]) != str(gid) for t in targets if t.get("externalId")):
        raise ValueError("抓取目标的外部 ID 与原版入口不一致")
    title = next((t["zh"] for t in targets if t.get("zh")),
                 next((t["name"] for t in targets if t.get("name")), slug))
    return re.sub("-+", "-", slug), title, gid

def write_engine(root, model, code, fixture_steps):
    templates = Path(__file__).resolve().parent / "typescript"
    engine = root / "backend/engine"
    engine.mkdir(parents=True, exist_ok=True)
    family = ENGINE_MODULES[model["family"]]
    for name, source in engine_sources(templates, family).items():
        (engine / (name + ".ts")).write_text(source.replace("__GAME_CODE__", code), encoding="utf8")
    # 仅保留已去除原局号、身份与余额的验算字段。运行引擎不导入测试样本。
    fixtures = root / "backend/fixtures"
    fixtures.mkdir()
    stripped = [{k:v for k,v in step.items() if k != "_wallet_ok"} for step in fixture_steps]
    (fixtures / "normal_spins.ts").write_text("export const normalSpins = " +
        json.dumps(stripped, ensure_ascii=True, separators=(",", ":"), allow_nan=False) + ";\n", encoding="utf8")
    save(fixtures / "engine-registry.json", {family: REGISTRY[family]})
    shutil.copyfile(templates / "verify-rules.mjs", fixtures / "verify-captures.mjs")
    if model.get("duel"):
        shutil.copyfile(templates / "verify-battle.mjs",fixtures / "verify-battle.mjs")
    (root / "backend/README.md").write_text(
        "# 游戏后端\n\n计算入口为 `engine/engine.ts`，适配器与试玩服务复用项目的 GameService。"
        "在 backend 目录执行 `node fixtures/verify-captures.mjs`，可使用本次脱敏盘面复核引擎、留出样本与新种子局。\n",
        encoding="utf8")

def audit_native_steps(model, steps, split):
    from symbol_ways import audit_step
    validator = Path(__file__).with_name("typescript") / "verify-rules.mjs"
    run = subprocess.run(["node", str(validator), "--stdin", "--capture-audit"], input=json.dumps(
        {"model":model, "steps":steps, "split":split}), text=True, encoding="utf8",
        capture_output=True, timeout=90)
    if run.returncode:
        raise RuleGap("该款 TypeScript 规则未通过原版状态链检查")
    rows = json.loads(run.stdout)
    if len(rows) != len(steps):
        raise RuleGap("逐步计奖验算返回了不完整的结果")
    result = []
    for i, (step, row) in enumerate(zip(steps, rows)):
        checked = audit_step(i, split, step, row["payout"], row["differences"])
        if "win_tier" in row:
            checked["win_tier"] = row["win_tier"]
        result.append(checked)
    return result


def verify_native_rules(config, steps, split):
    validator = Path(__file__).resolve().parent / "typescript/verify-rules.mjs"
    node = shutil.which("node")
    if not node:
        raise ValueError("本机缺少 Node.js；生成前需要用 TypeScript 引擎复算原始盘面")
    run = subprocess.run([node, str(validator), "--stdin"], input=json.dumps({"model":config,"steps":steps,"split":split},
                         ensure_ascii=True, allow_nan=False), capture_output=True, encoding="utf8",
                         errors="replace", timeout=120)
    try:
        result = json.loads(run.stdout)
    except ValueError:
        raise ValueError("TypeScript 规则检验执行失败，需核对本机 Node 版本及当前机制适配") from None
    if run.returncode or result.get("passed") is not True or result.get("mismatches"):
        mismatch = (result.get("mismatches") or [None])[0]
        reason = f"首条差异 {mismatch}" if mismatch else "未通过新盘面、有奖和零奖三项检查"
        raise RuleGap(f"TypeScript 引擎原始步骤回算或新局检验未通过。{reason}")
    return result

def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf8")

def write_profile(game_root, code, title, external_id, config, site=None, slug=None):
    root = Path(game_root)
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", code) or len(code) > 80:
        raise ValueError("不合法的平台游戏代码")
    if not re.fullmatch(r"[1-9][0-9]{0,9}", str(external_id)) or not isinstance(title, str) or not title.strip():
        raise ValueError("缺少游戏名称或厂商编号")
    if config.get("game_id") != code or config.get("title") != title:
        raise ValueError("规则模型与游戏工程标识不一致")
    profile = {
        "id": code, "entry": code.replace("-", "_") + "_client",
        "port": 18000 + zlib.crc32(code.encode("ascii")) % 26000, "games": [code],
        "capture": {"code": code, "brand": "PG", "title": title, "externalId": str(external_id), "minorUnit": 100},
    }
    if site:
        profile["capture"].update(sourceSite=site, sourceSlug=slug)
    _write_json(root / "instance/service.json", profile)
    _write_json(root / "instance/config" / (code + ".json"), config)
    (root / "start.mjs").write_bytes((Path(__file__).with_name("typescript") / "start.mjs").read_bytes())
    _write_json(root / "package.json", {"name":"gtt-"+code+"-source", "private":True, "type":"module",
        "engines":{"node":">=24.17.0"},"scripts":{"start":"node start.mjs game", "demo":"node start.mjs demo",
        "verify":"node backend/fixtures/verify-captures.mjs"}})
    (root / "start.bat").write_bytes(b'@echo off\r\nnode "%~dp0start.mjs" demo %*\r\npause\r\n')
