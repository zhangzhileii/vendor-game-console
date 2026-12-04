"""按 FP 单游戏归档生成 GTT 原版前端、TypeScript 引擎及逐局证据。"""
import argparse
import hashlib
import json
import os
from decimal import Decimal
from pathlib import Path
import re
import shutil
import product_store
import incremental
from product_store import safe_name
import subprocess
import sys
import tempfile
from uuid import uuid4

HERE = Path(__file__).resolve().parent
LIB = HERE / "lib"
sys.path.insert(0, str(LIB))
from captured_client import export_captured, private_session_values
from capture_round_audit import captured_rounds
from compile_engine import captured_steps, compile_rules, read_rules, symbol_paytable_gap
from emitter import ENGINE_MODULES, identity, save, verify_native_rules, write_engine, write_profile
from native_frontend import emit_native_frontend
from offline_samples import build_samples, game_info_failure
from reader import read_capture
from ways_engine import CaptureGap, RuleGap
from acceptance import wallet_check, acceptance_levels, describe_partial
from manual_review import DecisionRequired, ManualReview, deliver_manual, read_approvals, verify_service


class ConversionIssue(ValueError):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def emit(kind, **fields):
    print(json.dumps({"type": kind, **fields}, ensure_ascii=False), flush=True)


def stage(diagnosis, phase, percent, message):
    checks = diagnosis.setdefault("checks",{})
    previous = diagnosis.get("phase")
    if previous and previous != phase and checks.get(previous) == "running":
        checks[previous] = "passed"
    diagnosis["phase"] = phase
    diagnosis["verification_stage"] = "preflight" if phase in ("archive","client","protocol","rules") else "conversion"
    diagnosis["progress"] = percent
    if checks.get(phase) != "skipped":
        checks[phase] = "running"
    emit("progress", progress=percent, message=message, phase=phase, checks=checks, verification_stage=diagnosis["verification_stage"])


def menu_capture_gap(menus):
    locations = {}
    opening_menu = False
    opening_panel = False
    for key, label in (("rules", "玩法规则"), ("paytable", "赔付表")):
        panel = menus.get(key, {})
        actions = panel.get("actions", [])
        for resource in panel.get("missing", []):
            if key in actions:
                location = label
                opening_panel = True
            elif "menu" in actions:
                location = "打开操作菜单时"
                opening_menu = True
            else:
                location = "进入" + label + "前"
            labels = locations.setdefault(resource, [])
            if location not in labels:
                labels.append(location)
    if not locations:
        return ""
    items = ["、".join(labels) + " " + path for path, labels in locations.items()]
    steps = []
    if opening_menu:
        steps.append("先在原游戏展开操作菜单，等菜单按钮和图标加载")
    if opening_panel:
        steps.append("打开对应面板并滚动到配图")
    steps.append("保存上面缺件的完整响应后复验")
    return "原版菜单缺少可离线加载的抓取资源。" + "。".join(items[:6]) + "。" + "，".join(steps) + "。"


def convert(args, work, diagnosis, review=None, *, recheck_only=False):
    if recheck_only and review is not None:
        raise ValueError("归档复验不接受人工放行")

    def check(ok, key, label, error, passed):
        if not ok:
            if not review:
                raise error
            kind='needs_capture' if isinstance(error,CaptureGap) else getattr(error,'kind','needs_adapter')
            review.failure(key,label,str(error),kind)
        elif review:
            review.passed(key, label, passed)

    stage(diagnosis,"archive",5, "预检 FP 归档身份、正文摘要和同版启动记录")
    meta = {}
    related=[]
    def review_archive(gaps):
        review.gap_list('archive-selection','同版启动资料', gaps,'needs_capture')
    def inspect_vendor(target, root, sessions):
        from vendor_rounds import inspect
        brand=target['brand']
        if args.game and args.game!=target['site']:
            raise ValueError("入队游戏与抓取清单的目标编号不符")
        stage(diagnosis,"protocol",12,"核对各批次的厂商初始化、游戏动作和派彩回包")
        evidence=inspect(brand,root,sessions)
        diagnosis.update(archiveRevision=meta['revision'],vendor_rounds=evidence)
        counts=evidence['counts']
        played=counts.get('play',0)
        message=f"{brand} 共 {len(sessions)} 批，已识别初始化 {counts.get('init',0)} 次、游戏步骤 {played} 次，其中有派彩 {counts.get('paid',0)} 步。"
        if played or counts.get('unrecognized'):
            raise ConversionIssue("needs_adapter",message+f" 需适配 {brand} 的原版协议和 TypeScript 计奖服务。")
        raise CaptureGap(message+" 请在同一窗口保存入场、一次中奖和一次零奖及结算回包。")
    from shaolin_lineage import job_recordings
    sources_for_job = job_recordings(args.source, args.game, args.job, args.origin_family)
    rows, warnings = read_capture(args.source, metadata=meta, expected_revision=args.revision, round_sources=sources_for_job, related=related, inspect_vendor=None if review else inspect_vendor,
                                  **({'review_selection':review_archive} if review else {}))
    target = meta.get("target_game") or {}
    if not meta.get("fp_selection") or not target.get("externalId") or not target.get("site"):
        raise ValueError("请选择 FP 工作台已归档的单个游戏目录")
    game = dict(id=target["site"], brand=target.get("brand",""), externalId=target["externalId"],
                name=target.get("zh") or target.get("name"), nameEn=target.get("name",""))
    if args.game and args.game != game["id"]:
        raise ValueError("入队游戏与抓取清单的目标编号不符")
    diagnosis.update(game=game, archiveRevision=meta["revision"], selected=meta["fp_selection"], warnings=warnings)
    if review:
        review.passed('archive-identity', '归档身份和修订', f"已读取 {len(rows)} 条同版记录，目标为 {game['brand']}-{game['externalId']}。")
    if game["brand"] != "PG" and not review:
        stage(diagnosis,"protocol",12,"预检该厂商的协议适配")
        raise ConversionIssue("needs_adapter", f"尚无 {game['brand']} 的 TypeScript 回合适配器，需要开发支持该厂商的协议与计奖规则。")
    raw, product = work / "raw", work / "product"
    destination = args.output / "FP" / safe_name(f"{game['brand']}-{game['externalId']}-{game['name']}")
    previous=incremental.snapshot(args.output,game)
    baseline=previous['hash'] if previous else None
    inheritance=None
    if recheck_only:
        diagnosis["parent_hash"] = baseline

    def manual_output(*, complete_engine=False):
        if recheck_only:
            raise ConversionIssue("needs_adapter", "归档复验不能导出人工放行版")
        if diagnosis["checks"].get("full_verification")=="passed":
            diagnosis["checks"]["full_verification"]="pending"
            diagnosis["audit"]["acceptance"]["full_verification"]="pending"
        stage(diagnosis,"delivery",96,"保存已生成的文件、人工决定及验收记录")
        diagnosis["checks"]["delivery"]="passed"
        limited=(complete_engine and diagnosis.get('audit',{}).get('scope')=='base_lines'
                 and diagnosis['audit'].get('typescript',{}).get('passed') is True
                 and diagnosis['audit'].get('service_check',{}).get('compute')=='passed')
        return deliver_manual(work,destination,diagnosis,review,complete_engine=complete_engine,limited=limited,baseline=baseline,defer=args.stage_only,source=args.source)

    raw.mkdir()
    stage(diagnosis,"client",16, "预检原版入口、脚本、贴图和同版响应")
    chosen = meta["fp_selection"].get("startup_path") or ""
    partial_only=meta["fp_selection"].get("partial_only",False)
    pg_entry=bool(re.fullmatch(r"/[1-9][0-9]{0,9}/index\.html",chosen))
    if game["brand"]=="PG" and not partial_only:
        check(pg_entry,'client-entry','PG 游戏入口',CaptureGap("该厂商的启动页未能确定 PG 原生数字入口，请记录由大厅进入原版客户端的完整导航。"), chosen)
    check(meta["fp_selection"].get("startup_script_seen"),'client-script','原版启动脚本',
          CaptureGap("该次导航只找到游戏页面，缺少原版启动脚本。请冷启动游戏并等待主界面载入。"),"已取得同次导航的原版启动脚本。")
    private_values = private_session_values(rows)
    result = None if partial_only else export_captured(rows, raw, entry=chosen, private_values=private_values)
    if previous and (raw/'offline-assets.json').is_file():
        stage(diagnosis,'client',34,'核对旧版入口和主脚本，合并同版静态资源')
        inheritance=incremental.combine_assets(previous,raw,args.source,result,private_values)
        diagnosis['incremental']=inheritance
    diagnosis["resource_issues"] = missing = (result or {}).get("resource_issues", [])
    if missing:
        first = next((item for kind in ("failed", "needs_adapter", "needs_capture") for item in missing
                      if item.get("kind") == kind), missing[0])
        diagnosis["preflight_gaps"] = list(dict.fromkeys(item["reason"] for item in missing))
        if not review:
            raise ConversionIssue(first.get("kind","failed"), f"{len(missing)} 项原版资源未通过核对。{first['path']}：{first['reason']}。")
        for v in missing:
            review.gap_list('client-asset','原版资源核对',[v['origin']+v['path']+'：'+v['reason']],v.get('kind','failed'))
    exported=bool(result and result["status"]=="captured_candidate")
    if not partial_only:
        check(exported,'client-export','原版客户端文件',
              CaptureGap((result or {}).get("detail") or "当前批次缺少完整原版启动入口或入口脚本，请补抓冷启动全过程。"),
              f"已导出 {(result or {}).get('resource_count',0)} 项原版资源。")
    if not exported:
        if recheck_only:
            raise CaptureGap("同版启动资料不完整，不能进入自动验算。")
        if not (raw/'offline-assets.json').is_file():
            from manual_review import export_partial_sources
            if (raw/'client').exists():
                (raw/'client').rename(work/'unindexed-client')
            export_partial_sources(rows,raw,game,chosen,private_values,review)
        if partial_only:
            diagnosis["checks"]["client"]="skipped"
        return manual_output()
    manifest = json.loads((raw / "offline-assets.json").read_bytes())
    # 静态规则与中奖样本可以分别检查。协议不全时也保留可确定的资源缺项。
    rule_materials = None
    try:
        rule_materials = read_rules(raw,manifest)
    except (RuleGap,KeyError,TypeError,IndexError,ValueError) as exc:
        diagnosis["preflight_gaps"] = [str(exc) if isinstance(exc,RuleGap) else "原版规则资料的结构尚待适配。"]
    if rule_materials is not None:
        diagnosis["rule_sources"]=rule_materials[2]
        if not any(item.get("paytable") for item in rule_materials[2]):
            diagnosis["preflight_gaps"] = [symbol_paytable_gap(rule_materials[2])]
    stage(diagnosis,"protocol",45, "预检原版协议、游戏身份及完整结算记录")
    if review and (game["brand"]!="PG" or not pg_entry):
        review.failure('protocol-family','计算服务协议',f"尚无与本款 {game['brand']} 入口匹配的协议适配器。本次可导出归档中的原版资源。")
        return manual_output()
    bundle, samples = build_samples(rows, entry_path=manifest["entry"]["path"], entry_origin=manifest["entry"]["origin"],
                                    captured_assets=(raw, manifest),separate_wallet=True,
                                    live_verified_openings=meta["fp_selection"].get("verified_archive_openings", ()))
    diagnosis["samples"] = {k:v for k,v in samples.items() if k != "binary_protocol"}
    binary = samples.get("binary_protocol")
    if binary:
        diagnosis["binary_protocol"] = {k:v for k,v in binary.items() if k != "steps"}
    check(bundle.get("bootstrap_game"),'protocol-identity','同款游戏协议关联',
          CaptureGap("未能把原版数字入口、会话验证与唯一的 GameInfo 接口对应到同款游戏。请在同一窗口重新入场并保存初始化。"),
          str(bundle.get("bootstrap_game")))
    if binary and not bundle.get("pg_binary"):
        stats = binary["responses"]
        incomplete = any(not values.get("decoded") and not values.get("unreadable") and not values.get("other_format") for values in stats.values())
        detail = "、".join(binary.get("gaps",{})) or "未取得可核对的 GameInfo 和 Spin 正文"
        kind = binary.get("failure_kind") or ("needs_capture" if incomplete and not binary.get("gaps") else "needs_adapter")
        check(False,'protocol-decode','二进制玩法解码',ConversionIssue(kind, "二进制玩法协议未通过解码：" + detail + "。"),'')
    check(bundle.get("game_info"),'protocol-info','初始化回包',ConversionIssue(*game_info_failure(samples)),"已读取同版 GameInfo。")
    check(samples.get("observed_spin_responses"),'protocol-spin','Spin 回包',CaptureGap("该次游戏启动未保存 Spin 回包，请在同一窗口执行普通旋转至结算。"),
          f"已读取 {samples.get('observed_spin_responses',0)} 个 Spin 响应。")
    if not samples.get("complete_rounds"):
        reason = "、".join(samples.get("gaps",{})) or "未取得闭合回合"
        check(False,'protocol-rounds','完整回合',ConversionIssue("needs_adapter" if samples.get("gaps",{}).get("Spin 字段结构未适配") else "needs_capture",
                              "该次启动没有可供回放的完整回合：" + reason + "。"),'')
    if review and (not bundle.get('bootstrap_game') or not bundle.get('game_info') or not samples.get('observed_spin_responses') or (binary and not bundle.get('pg_binary'))):
        return manual_output()
    if binary and samples.get('complete_rounds'):
        from pg_capture import verify_replay
        diagnosis["binary_replay"] = verify_replay(bundle)
        check(diagnosis["binary_replay"]["passed"],'protocol-replay','二进制回放与恢复',
              ConversionIssue("needs_adapter", "PG 二进制回放的原版返回、重复请求或重进恢复未通过核对，详见报告。"),"原版返回、重复请求和重进恢复通过。")
    stage(diagnosis,"rules",58, "预检玩法要求、原版线图、逐步派彩与余额")
    source = captured_rounds(rows,bundle)
    development = None
    if (game["externalId"],bundle["bootstrap_game"],bundle.get("bootstrap_version")) == ("67","shaolin-soccer","v4"):
        from shaolin_soccer import independent_development
        development=independent_development(args.source,meta,raw,manifest,rows,bundle,args.job, args.origin_family)
    def earlier_hallow(sources):
        from hallow_development import previous
        return previous(args.source,meta,raw,manifest,rows,bundle,sources,args.job,args.origin_family)

    from archive_inputs import wallets as wallet_paths
    wallets=args.wallet or wallet_paths(HERE.parent)
    def batch_wallet(group,records):
        evidence={'source_rounds':{'rounds':[{'steps':records}]}}
        return wallet_check(group['rows'],evidence,group.get('window'),game['externalId'],wallets)

    line_fixtures=[]
    def review_rule_gaps(gaps,kind='needs_capture'):
        review.gap_list('rules', '规则与回合样本', gaps,kind)
    model, audit = compile_rules(rows, raw, manifest, bundle, native=True, rule_materials=rule_materials, source_rounds=source,
                                 independent=development, earlier_hallow=earlier_hallow, review_gaps=review_rule_gaps if review else None,
                                 line_groups=related,line_fixtures=line_fixtures,wallet_reader=batch_wallet)
    if development:
        audit["independent_development"]=development["source"]
    # 原启动批次单独保留，跨批审计的真实范围见 batches、steps 和 每条记录的 archive_row。
    audit["source_rounds"] = source
    if meta["fp_selection"].get("unfinished_tail"):
        audit["sample_selection"] = {k:meta["fp_selection"][k] for k in
                                     ("round_session","round_start_row","ranked_sample_steps","unfinished_tail")}
    if inheritance:
        audit['incremental']=inheritance
    diagnosis["audit"] = audit
    decoded = [item for round_record in audit["source_rounds"].get("rounds",[]) for item in round_record["steps"]]
    wins = sum(item.get("payout",0) > 0 for item in decoded)
    if audit.get('scope')=='base_lines':
        audit['source_rounds_scope']='仅启动所选导航。跨批汇总见 batches，逐步验算见 steps。'
        if line_fixtures:
            decoded=line_fixtures
        # 读图失败时还没有跨批统计，保留已解码的原版回合及派彩数。
        if 'paid_steps' in audit:
            wins=audit['paid_steps']
    decoded_count = audit['paid_starts'] if audit.get('scope')=='base_lines' and 'paid_steps' in audit else len(decoded)
    diagnosis["coverage"] = dict(decoded_steps=decoded_count, paid_steps=wins, paytable_symbols=audit.get("paytable_symbols",0))
    if not model:
        details = list(audit.get("preflight_gaps") or audit.get("gaps",[])[:1] or ["该玩法尚无可验证的计奖实现。"])
        if review and audit.get("gaps") and audit["gaps"][0] != " ".join(details):
            details.append(audit["gaps"][0])
        diagnosis["preflight_gaps"] = list(dict.fromkeys([*details,*diagnosis.get("preflight_gaps",[])]))
        fixture = describe_partial(audit)
        if difference := audit.get("first_difference"):
            fields = "、".join(difference["fields"])
            grade = difference.get("win_tier")
            grade_detail = (f" 状态 {grade['state']} → {grade['next']}，原站奖级 {grade['captured']}，"
                            f"本地奖级 {grade['calculated']}。" if grade else "")
            issue = ConversionIssue("needs_adapter", f"第 {difference['round']} 局（全批第 {difference['step']} 步，"
                                   f"输入行 {difference['input_row']}）需核对 {fields}。"
                                   f"原站派彩 {difference['captured']}，本地复算 {difference['calculated']}。{grade_detail}")
            check(False,'rules-settlement','实际回合派彩',issue,'')
        message=f"所选同版批次解码 {diagnosis['coverage']['decoded_steps']} 步，有派彩 {wins} 步。"
        if fixture:
            diagnosis["local_fixture"]=fixture
            diagnosis["checks"]["local_fixture"]="passed"
            message+=f"其中 {len(fixture['rounds'])} 个闭合回合可供本地结算联调，运行入口在报告的 local_fixture.usage。"
        if review:
            # compile_rules 既可能提前给出多条预检缺口，也可能在用户放行后遇到实际建模错误。
            review_rule_gaps(diagnosis["preflight_gaps"],audit.get('failure_kind','needs_adapter'))
            return manual_output()
        raise ConversionIssue(audit.get("failure_kind","needs_adapter"), message)
    if model.get("family") not in ENGINE_MODULES:
        check(False,'rules-engine','TypeScript 引擎模板',ConversionIssue("needs_adapter", f"玩法 {model.get('family')} 尚无对应的 TypeScript 引擎。"),'')
        return manual_output()
    if review:
        review.passed('rules-model','计算模型生成',f"规则族 {model['family']}，已取得 {len(decoded)} 个解码步骤。")
    if audit.get('scope')=='base_lines':
        layout=audit['layout']
        count=sum(bool(batch['spins']) for batch in audit['batches'])
        message=f"识别为 {layout['columns']} 列 × {layout['rows']} 行固定线，读出 {layout['lines']} 条路线。合用 {count} 批 {len(line_fixtures)} 条 Spin，独立留出 {audit['holdout_steps']} 条。"
        if review:
            review.passed('fixed-lines','规则图与跨批次证据',message)
        else:
            stage(diagnosis,'rules',66,message)
    else:
        audit["source_wallet"]=wallet_check(rows,audit,meta.get("round_window"),game["externalId"],wallets)
    if review and audit["source_wallet"]["status"]=="failed":
        review.failure('rules-wallet','原站钱包逐步核对','原始回合余额或对应的钱包回执存在差异，详见逐局验收报告。')
    provider = chosen.split("/")[1]
    if provider != game["externalId"]:
        label = re.sub(r"[^a-z0-9]","", game["nameEn"].lower())
        declared = re.sub(r"[^a-z0-9]","", str(bundle.get("bootstrap_game","")).lower())
        if not label or declared != label:
            raise CaptureGap(f"工作台游戏号 {game['externalId']} 与 PG 原版入口 {provider} 不同，英文名称与业务协议标识也无法一一对应。请在同一窗口补抓选中游戏、导航和 GameInfo。")
    slug, title, gid = identity(bundle, manifest, [dict(target_game={**target,"externalId":provider})])
    code = slug[:44].rstrip("-") + "-" + hashlib.sha256(("fp/"+slug).encode()).hexdigest()[:12]
    info = next(iter(bundle["game_info"].values()))["ls"]["si"]
    coin = Decimal(str(info["cs"])) * 100
    if coin != coin.to_integral_value() or coin <= 0:
        check(False,'rules-coin','初始币值精度',ConversionIssue("needs_adapter","原版初始押注不能精确表示为整数分"),'')
        return manual_output()
    config = dict(model, implementation=ENGINE_MODULES[model["family"]], game_id=code, version="1.0.0", title=title,
                  initial_board=info["rl"], initial_bet={"coin_minor":int(coin),"level":info["ml"]})
    if inheritance:
        incremental.combine_rules(previous,config,inheritance)
    steps = line_fixtures or captured_steps(rows, bundle)
    stage(diagnosis,"typescript",73, "预检通过。使用 TypeScript 独立复算抓取样本和新种子回合")
    try:
        verified = verify_native_rules(config, steps, audit["training_steps"])
    except (RuleGap,ValueError,subprocess.TimeoutExpired) as exc:
        if not review:
            raise
        review.failure('typescript-rounds','TypeScript 独立验算',str(exc))
        verified=dict(passed=False,examples={},reason=str(exc))
    else:
        if review:
            review.passed('typescript-rounds','TypeScript 独立验算',f"已复算 {len(steps)} 个同版步骤并测试新种子回合。")
    audit["typescript"] = verified
    if verified.get('battle'):
        proof=verified['battle']['real']
        audit['battle_checks']=verified['battle']
        if proof['differences']:
            audit['issues'].append(dict(kind='needs_adapter',reason=f"对战步骤有 {len(proof['differences'])} 处差异，请核对逐局报告。"))
        if proof['linked']>proof['continuous']:
            audit['issues'].append(dict(kind='needs_capture',reason=f"按上一步编号关联的 {proof['linked']} 次中，{proof['linked']-proof['continuous']} 次力量进度不连续。请固定同一投注档，连续录制至少一次力量增加及下一次旋转，并保存切档前后画面。"))
    if verified.get('rule_boards'):
        boards=verified['rule_boards']
        if review:
            review.passed('line-boards','按赔付表构造盘面',f"覆盖 {boards['lines']} 条线、{len(boards['cases'])} 个符号与连线组合、{boards['full_screens']} 个同符号满屏。单列测试，不计入原站样本。")
    config["supported_features"] = ["normal-spin"]
    if model["family"] == "fortune-ox-ten-lines":
        config["supported_features"].extend(["respin", "full-screen-multiplier"])
    elif any(s.get("st") == 4 for s in steps):
        config["supported_features"].append("cascade")
    if "free" in verified["examples"]:
        config["supported_features"].append("free-spins")
    if config.get('duel'):
        config['supported_features'].extend(['gesture-duel','power-by-bet','mini-gesture','free-spins'])
        config['supported_features']=list(dict.fromkeys(config['supported_features']))
    config["original_probability_verified"] = False
    product.mkdir()
    write_engine(product, model, code, steps)

    def verify_history():
        if inheritance:
            stage(diagnosis,'typescript',82,'使用本次生成的 TypeScript 引擎复算旧版已通过的回合')
            new_group=dict(steps=[{k:v for k,v in step.items() if k!='_wallet_ok'} for step in steps],split=audit['training_steps'])
            incremental.verify_previous(previous,product,inheritance,new_group)
            if review:
                review.passed('previous-regression','旧版玩法回归',incremental.summary(inheritance).strip())

    if recheck_only:
        # 在私有临时目录复算历史样本。此路径无前端、无交付清单、无合并或发布。
        write_profile(product, code, title, gid, config, "fp", slug)
        verify_history()
        diagnosis["checks"]["typescript"] = "passed"
        return None
    try:
        client = emit_native_frontend(raw, product, code, manifest, bundle, duel=bool(model.get("duel")))
    except ValueError as exc:
        # 来源身份、文件摘要与保密检查始终有效。格式适配不足时可单独交付原件。
        if not review or not str(exc).startswith(('原生客户端需要适配资源类型','原版 plist 配置结构',
              '原版 HTML 缺少可定位','多个采集资源映射','没有抓取到原版启动 HTML','原生协议需要本版已核对')):
            raise
        review.gap_list('client-adapter','原版前端本地适配',[str(exc)])
        product.rename(work/'partial-build')
        return manual_output()
    protocol = (product / "backend/fixtures/client-protocol.ts").read_bytes()
    if any(value in protocol for value in private_values):
        raise ValueError("生成的客户端协议资料仍含抓取时的身份凭据，需完善字段脱敏。")
    write_profile(product, code, title, gid, config, "fp", slug)
    profile_path = product / "instance/service.json"
    profile = json.loads(profile_path.read_bytes())
    profile["capture"].update(externalId=game["externalId"], providerGameId=str(gid))
    save(profile_path, profile)
    verify_history()
    for module in (product/"backend").rglob("*.ts"):
        original = module.read_bytes()
        nested = original.replace(b'from "../../../../other/', b'from "../../../../../other/')
        if nested != original:
            module.write_bytes(nested)
    runtime = product / "backend/runtime"
    shutil.copytree(LIB / "runtime", runtime)
    for module in runtime.rglob("*.js"):
        original = module.read_bytes()
        if b"__GAME_CODE__" in original:
            module.write_bytes(original.replace(b"__GAME_CODE__", code.encode("ascii")))
    (product / "instance/data").mkdir(exist_ok=True)
    stage(diagnosis,"service",88, "启动成品，断开外网验收原版 Spin、玩法规则和赔付表图片")
    save(product / "docs/逐局验收.json", audit)
    def api_passed():
        stage(diagnosis,'service',91,'计算与玩家接口已通过，浏览器正在断网核验原版界面与菜单')
        review.passed('service-api','计算与玩家接口','已核对服务身份、认证、玩家入场、Spin 扣注和余额。')
    def service_check():
        command=[shutil.which("node") or "node", "start.mjs", "--verify", str(work / "verify.sqlite3"),
                 "--check-browser",sys.executable,str(HERE/"browser_check.py")]
        if review:
            return verify_service(command, product, api_passed)
        checked = subprocess.run(command, cwd=product,capture_output=True,encoding="utf8",errors="replace",timeout=290)
        if checked.returncode:
            raise ValueError("生成项目启动验收失败。" + (checked.stderr or checked.stdout).strip()[-1500:])
        return json.loads(checked.stdout)
    try:
        audit["service_check"] = review.service_result(product, service_check) if review else service_check()
    except (ValueError,subprocess.TimeoutExpired) as exc:
        if not review:
            raise
        review.failure('service-start','计算接口与本地试玩',str(exc))
        audit['service_check']=dict(compute='failed',clientBrowser=dict(status='pending',reason='计算服务未通过启动验收。'))
        audit["acceptance"]=acceptance_levels(audit,audit["source_wallet"],audit["service_check"]["clientBrowser"])
        diagnosis["checks"].update(audit["acceptance"])
        return manual_output(complete_engine=True)
    audit["acceptance"]=acceptance_levels(audit,audit["source_wallet"],audit["service_check"]["clientBrowser"])
    diagnosis["checks"].update(audit["acceptance"])
    history_path = product/"instance/history-profile.json"
    if history_path.is_file():
        history = json.loads(history_path.read_bytes())
        witness = audit["service_check"].get("history", {})
        history["verification"].update(witness.get("checks", {}))
        history["missing"] = witness.get("missing", [])
        history["archive_revision"] = meta["revision"]
        archive = args.source / "manifest.json" if args.source.is_dir() else args.source
        if archive.name == "manifest.json" and archive.is_file():
            from history_inventory import captured
            evidence = captured(archive)
            if evidence["revision"] != meta["revision"]:
                raise ValueError("History 核对期间原始归档已变化，请重新选择批次。")
            # 不向发行资料复制本地路径、原始请求或会话信息。
            history["capture"] = {k: evidence[k] for k in
                ("summary", "list", "nonempty", "detail_files", "invalid", "next")}
        else:
            history["capture"] = {"next": ["本次使用 HAR，请另核对原版单局资源和日期操作。"]}
        history["status"] = ("failed" if "failed" in history["verification"].values() else "pending")
        save(history_path, history)
        audit["history"] = history
        audit["acceptance"]["history"] = history["status"]
        diagnosis["checks"]["history"] = history["status"]
        client["history_profile"] = history
        save(product / "docs/逐局验收.json", audit)
    menus = audit["service_check"].get("menuAssets", {})
    gap = menu_capture_gap(menus)
    if not review and gap:
        raise ConversionIssue("needs_capture", gap)
    if review and 'service-api' not in review.records:
        api_passed()
    if review and audit['service_check']['clientBrowser'].get('status')=='passed':
        review.passed('service-browser','原版界面 Spin','浏览器从原版游戏界面发起 Spin 并核对回包中的扣注、派奖与余额。')
    for key, label in (("rules","玩法规则"), ("paytable","赔付表")):
        panel = menus.get(key, {})
        missing=menu_capture_gap({key:panel})
        detail = "、".join(panel.get("unverified",[])[:3]) or panel.get("reason") or "未取得原版面板的正文与配图证据"
        check(not missing and panel.get("status")=="passed",'service-'+key,label+"离线验收",
              ConversionIssue("needs_capture" if missing else "needs_adapter",missing or label+"的离线验收待适配。"+detail+"。"),
              f"断网打开原版面板并核对 {panel.get('images_seen',0)} 张配图。")
    if audit.get('scope')=='base_lines':
        # 仅复用同一脚本实际观察过的延迟请求。新批次补齐后自动撤销相应缺件提示。
        saved={v['path'] for v in manifest['assets']}
        scripts={v.get('source_sha256') for v in manifest['assets'] if v['path'].endswith('.js')}
        for panel in json.loads((LIB/'observed_panels.json').read_bytes()):
            if panel['script_sha256'] not in scripts:
                continue
            missing=sorted(set(panel['paths'])-saved)
            audit.setdefault('observed_panels',[]).append(dict(**panel,missing=missing))
            if missing:
                audit['issues'].append(dict(kind='needs_capture',reason=
                    f"{panel['panel']}仍缺 {len(missing)} 个已知文件，路径见逐局报告 observed_panels。"+panel['action']))
        history=audit.get('history',{})
        if history.get('status')=='failed':
            detail='、'.join(str(x) for x in history.get('missing',[])[:3])
            missing_history=[s.split(' HTTP ')[0] for s in history.get('missing',[]) if ' HTTP 404' in s
                             and not any(path.endswith('/'+s.split(' HTTP ')[0]) for path in saved)]
            if missing_history:
                audit['issues'].append(dict(kind='needs_capture',reason='请打开历史单局回放并等到画面显示，保存同版资源 '+'、'.join(missing_history)))
            else:
                audit['issues'].append(dict(kind='needs_adapter',reason='历史回放未通过，请核对本地资源映射和回放协议。'+detail))
        if history.get('capture',{}).get('summary')==0:
            audit['issues'].append(dict(kind='needs_capture',reason='缺少原站历史查询证据。请打开历史记录，选择有记录的日期并展开单局详情和回放。'))
        audit['gaps']=[v['reason'] for v in audit['issues']]
    if audit.get('scope')=='base_lines' or (review and review.skipped):
        return manual_output(complete_engine=True)
    if review:
        audit.update(review.report())
    save(product / "docs/逐局验收.json", audit)
    save(product / "docs/转换结果.json", dict(game=game, game_code=code, archiveRevision=meta["revision"], client=client,
           status="converted", source_site="fp", acceptance=audit["acceptance"],unsupported=audit.get("gaps",[])))
    from delivery import write_delivery
    stage(diagnosis,"delivery",96,"核对游戏身份、成品文件和交付清单")
    write_delivery(product, game)
    if destination.parent.resolve() != args.output / "FP":
        raise ValueError("成品来源目录是外部链接，请检查 completed/FP")
    destination.parent.mkdir(parents=True, exist_ok=True)
    return product_store.deliver(product,args.output,game,baseline,meta["revision"],args.stage_only,args.source)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True,type=Path)
    parser.add_argument("--output", required=True,type=Path)
    parser.add_argument("--work",type=Path)
    parser.add_argument("--origin-family",help="用本工作台签发的原票家族限定少林足球的独立开发归档。")
    parser.add_argument("--job", default=uuid4().hex)
    parser.add_argument("--stage-only",action="store_true",help="交由转换队列复核抓取修订后再合入")
    parser.add_argument("--revision")
    parser.add_argument("--game")
    parser.add_argument("--wallet",type=Path,help="指定唯一回执库。默认按原游戏窗口在普通和演示商户钱包中查找。")
    parser.add_argument("--interactive",action="store_true",help="每项未通过的验收等待操作员决定。")
    parser.add_argument("--skip-file",type=Path,help="限本任务、同修订明确批准的条件编号 JSON 列表。")
    args = parser.parse_args()
    args.output = args.output.resolve()
    workdir = (args.work or HERE.parent / "instance/conversions").resolve()
    workdir.mkdir(exist_ok=True, parents=True)
    diagnosis = {}
    review = None
    try:
        if args.skip_file and not args.interactive:
            raise ValueError("仅交互任务可使用人工放行条件文件。")
        if args.interactive:
            cache=workdir / ('review-'+safe_name(args.job)+'.json')
            review=ManualReview(read_approvals(args.skip_file),diagnosis,emit,cache)
        args.output.mkdir(exist_ok=True, parents=True)
        if not args.stage_only:
            product_store.recover(args.output)
        # 暂存与成品位于同一卷；工作台突然退出时，completed 也只包含完整成品。
        stage_root = workdir if workdir.stat().st_dev == args.output.stat().st_dev else args.output.parent / ".conversion-work"
        stage_root.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="generating-", dir=stage_root, ignore_cleanup_errors=True) as stage:
            target = convert(args, Path(stage), diagnosis, review)
        if review:
            review.cache.unlink(missing_ok=True)
        audit=diagnosis.get('audit',{})
        if audit.get('scope')=='base_lines' and (target/'普通局清单.json').is_file():
            count=sum(bool(batch['spins']) for batch in audit['batches'])
            layout=audit['layout']
            message=(f"普通局已生成。{layout['columns']} 列 × {layout['rows']} 行，{layout['lines']} 条固定线。"
                     f"{count} 批合计 {audit['verified_steps']}/{len(audit['steps'])} 步线奖吻合，独立留出 {audit['holdout_steps']} 步。"
                     f"实际命中 {audit['fixed_payline_coverage']['observed_paths']} 种线型。")
            if audit.get('battle_checks'):
                message+=' 已加入分档力量、小游戏、双方出拳和免费旋转。特殊玩法为本地推导，仍需补齐原件和结算证据。'
            if audit['acceptance']['local_playable']!='passed':
                message+=' 原版界面 Spin 待核实。'
            message+=incremental.summary(audit.get('incremental'))
            emit('result',success=True,message=message,checks=diagnosis['checks'],verification_stage='conversion',
                 output=str(target),report=str(target/'docs/逐局验收.json'),delivery_mode='base_lines',issues=audit['issues'],
                 components=dict(frontend=True,calculation=True,launch_script=True),
                 skipped=list(review.skipped.values()) if review else [])
            return 0
        if review and review.skipped:
            evidence=json.loads((target/'docs/转换结果.json').read_bytes())
            contents='原版前端、TypeScript 计算服务及启动脚本' if evidence['components']['calculation'] else '已取得的原版前端资源，缺少可启动的计算服务'
            message=f"转换成功（人工放行 {len(review.skipped)} 项）。已导出{contents}。"+incremental.summary(diagnosis.get('incremental'))
            diagnosis["checks"]["delivery"]="passed"
            emit("result",success=True,message=message,checks=diagnosis["checks"],verification_stage="conversion",
                 output=str(target),report=str(target/'docs/逐局验收.json'),delivery_mode="manual",components=evidence['components'],
                 skipped=list(review.skipped.values()))
            return 0
        audit = diagnosis["audit"]
        rounds = audit["source_rounds"]
        message = (f"原版资源、TypeScript 逐局验算与本地服务检查通过。"
                   f"玩法规则和赔付表已通过离线核验。"
                   f"完整有奖局 {rounds['winning_closed_rounds']}，零奖局 {rounds['zero_closed_rounds']}。"
                   f"留出样本有派彩 {audit['holdout_paid_steps']} 步、零派彩 {audit['holdout_zero_steps']} 步。")
        if lines := audit.get("fixed_payline_coverage"):
            message += f"规则图已核对 {lines['rule_paths']} 条，样本命中 {lines['observed_paths']} 种线型。"
        if derived := audit.get("rule_derivation"):
            message += f"指定盘面验算通过 {len(derived['cases'])} 项。"
            for feature,count in derived['natural_rounds'].items():
                message += f"本批「{feature}」自然出现 {count} 局。"
        proof=audit["source_wallet"]
        message+=f" 原站钱包回执逐步吻合 {proof['matched']}/{proof['expected']}。"
        if audit.get("history"):
            message += (" History 存在失败项，详见逐局报告。" if audit["history"]["status"]=="failed"
                        else " History 尚有未核实项，详见逐局报告。")
        if audit["acceptance"]["local_playable"]!='passed':
            message+=' '+audit['service_check']['clientBrowser']['reason']
        diagnosis["checks"]["delivery"] = "passed"
        message+=incremental.summary(audit.get('incremental'))
        emit("result", success=True, message=message, delivery_mode="verified",components=dict(frontend=True,calculation=True,launch_script=True),
             checks=diagnosis["checks"], verification_stage="conversion", output=str(target),
             report=str(target / "docs/逐局验收.json"))
    except DecisionRequired as exc:
        report = workdir / ("failure-" + safe_name(args.job) + "-" + uuid4().hex[:8] + ".json")
        checks=dict(diagnosis["checks"],**{exc.decision['stage']:'failed'})
        save(report,{**diagnosis,"checks":checks,"reason":str(exc),"failure_kind":exc.decision.get('kind'),
                     "decision":exc.decision,**review.report()})
        emit("result",success=False,message=str(exc),failure_kind=exc.decision.get('kind'),decision=exc.decision,checks=checks,progress=diagnosis['progress'],
             verification_stage=diagnosis["verification_stage"],report=str(report))
        return 2
    except Exception as exc:
        report = workdir / ("failure-" + safe_name(args.job) + "-" + uuid4().hex[:8] + ".json")
        message = str(exc) or type(exc).__name__
        for gap in diagnosis.get("preflight_gaps",[]):
            if gap not in message:
                message += " " + gap
        kind = ("needs_capture" if isinstance(exc,CaptureGap) else "needs_adapter" if isinstance(exc,RuleGap)
                else getattr(exc,"kind","failed"))
        if diagnosis.get("phase"):
            diagnosis["checks"][diagnosis["phase"]] = "failed"
        save(report, {**diagnosis,"reason":message,"failure_kind":kind})
        emit("result", success=False, message=message, failure_kind=kind, checks=diagnosis.get("checks",{}),
             verification_stage=diagnosis.get("verification_stage"), output=None, report=str(report))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
