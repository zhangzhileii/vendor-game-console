"""人工转换的验证决策和本地交付记录；只读同版抓取，产物在暂存完成后整体发布。"""
import hashlib
import json
import re
import subprocess
import tempfile
import threading
from collections import defaultdict
from pathlib import Path, PurePosixPath
from subprocess import TimeoutExpired

from emitter import save


class DecisionRequired(Exception):
    def __init__(self, decision):
        super().__init__(decision['reason'])
        self.decision = decision


class ManualReview:
    def __init__(self, allowed, diagnosis, emit, cache):
        self.allowed = set(allowed)
        self.diagnosis = diagnosis
        self.emit = emit
        self.records = {}
        self.skipped = {}
        self.cache = cache

    def record(self, key, label, reason, status, kind=None):
        d = self.diagnosis
        phase = d['phase']
        item = dict(id=key, label=label, reason=reason, stage=phase)
        if kind:
            item['kind']=kind
        self.records[key] = dict(item, status=status)
        if status == 'skipped':
            self.skipped[key] = item
            d['checks'][phase] = 'skipped'
        self.emit('progress', progress=d['progress'], message=label + ' · ' + reason, phase=phase,
                  checks=d['checks'], verification_stage=d['verification_stage'], detail=self.records[key])
        return item

    def failure(self, key, label, reason, kind="needs_adapter"):
        if key not in self.allowed:
            raise DecisionRequired(self.record(key, label, reason, 'failed',kind))
        self.record(key, label, reason, 'skipped',kind)

    def gap_list(self, prefix, label, reasons, kind="needs_adapter"):
        for reason in dict.fromkeys(reasons):
            # 同一归档修订按具体原因授权，新增路径或变化后的规则需要重新展示。
            suffix = hashlib.sha256(reason.encode()).hexdigest()[:16]
            self.failure(prefix + '-' + suffix, label, reason,kind)

    def passed(self, key, label, reason):
        self.record(key, label, reason, 'passed')

    def report(self):
        return {'skipped':list(self.skipped.values()), 'conditions':list(self.records.values())}

    def service_result(self, product, execute):
        # 重试用实际生成文件的摘要确定是同一套服务和前端。
        here=Path(__file__).resolve().parent
        inputs=[(p.relative_to(product).as_posix(),p) for p in sorted(product.rglob('*')) if p.is_file()]
        inputs.extend((p.name,p) for p in (here/'browser_check.py',here/'menu_check.py',here/'menu-check.js',
                      here.parent/'recorder/game-probe.js',here.parent/'recorder/game_probe.py') if p.is_file())
        fingerprint=hashlib.sha256(self.diagnosis['archiveRevision'].encode())
        for name,path in inputs:
            fingerprint.update(name.encode()+b'\x00')
            with path.open('rb') as stream:
                fingerprint.update(hashlib.file_digest(stream,'sha256').digest())
        key=fingerprint.hexdigest()
        if self.allowed and self.cache.is_file():
            cached=json.loads(self.cache.read_bytes())
            if cached.get('key')==key:
                if 'error' in cached:
                    raise ValueError(cached['error'])
                return cached['result']
        try:
            result=execute()
        except TimeoutExpired:
            msg='生成的本地服务与浏览器未在验收时限内完成。'
            save(self.cache,dict(key=key,error=msg))
            raise ValueError(msg) from None
        except ValueError as exc:
            save(self.cache,dict(key=key,error=str(exc)))
            raise
        save(self.cache,dict(key=key,result=result))
        return result


def read_approvals(file):
    values = json.loads(file.read_bytes()) if file else []
    if not isinstance(values,list) or not all(isinstance(k,str) and re.fullmatch(r'[a-z0-9_-]{1,120}', k) for k in values):
        raise ValueError('人工放行文件必须是本任务的验证条件编号列表')
    return values


def export_partial_sources(rows, directory, game, entry, private_values, review):
    from captured_client import ASSETS, MAX_FILES, MAX_TOTAL, _public_body, query_secrets, write_asset
    from fp_sources import static_key
    # 没有可识别的启动链时，只接收同一窗口里明确归属本款游戏的公开静态文件。
    scope='/' + game['externalId'] + '/'
    groups=defaultdict(list)
    secrets=set(private_values)
    for row in rows:
        secrets.update(query_secrets(row['url']))
        key=static_key(row)
        if key and row.get('status')==200 and (key[1].startswith(scope) and PurePosixPath(key[1]).suffix.lower() in ASSETS
                                               or entry and key[1]==entry):
            groups[key].append(row)
    assets=[]
    used=0
    for key, members in sorted(groups.items()):
        if len(assets)>=MAX_FILES:
            raise ValueError('单款资源数量超过转换器上限。')
        try:
            data=_public_body(members)
            item=write_asset(directory,key,data,members[0]['mime'].split(';',1)[0].lower(),secrets,set(),MAX_TOTAL-used)
        except ValueError as exc:
            review.gap_list('partial-asset','部分资源导出',[key[1]+'：'+str(exc)])
            continue
        assets.append(item)
        used+=item['output_bytes']
    if assets:
        save(directory/'offline-assets.json',dict(schema=1,entry=None,launch={},assets=assets))


def verify_service(command, product, api_passed):
    # 后续浏览器验收可持续数分钟，先将服务接口的真实通过时间报告给工作台。
    with tempfile.TemporaryFile() as output, subprocess.Popen([*command,'--report-progress'],cwd=product,
              stdout=output,stderr=subprocess.PIPE,encoding='utf8',errors='replace') as process:
        errors=[]
        def consume():
            for line in process.stderr:
                if line.strip()=='FP_CHECK:service-api':
                    api_passed()
                else:
                    errors.append(line)
        thread=threading.Thread(target=consume,daemon=True)
        thread.start()
        try:
            status=process.wait(timeout=260)
        except TimeoutExpired:
            process.kill()
            process.wait()
            raise
        finally:
            thread.join()
            process.stderr.close()
        output.seek(0)
        if status:
            raise ValueError('生成项目启动验收失败。'+(''.join(errors) or output.read().decode('utf8','replace')).strip()[-1500:])
        return json.load(output)


def write_base_notes(product,audit):
    layout=audit['layout']
    coverage=audit['fixed_payline_coverage']
    checks=audit.get('acceptance',{})
    proof=audit.get('typescript',{}).get('rule_boards') or {}
    wallet=audit.get('source_wallet',{})
    text=[f"# {audit['game']['name']}普通局验收", "",
          "仅供本地核对。双击上一级的 `start.bat` 启动。特殊玩法和原厂概率尚未验证，不能发布到 GTT。",
          "本地已实现分档力量、小游戏、三次出拳及双方免费旋转。随机模型、小游戏实付和未录完整的奖励结算待核对。"
          if audit.get('battle') else "本地按同版普通盘面分轴抽样，不能据此推算原厂 RTP。",
          "", "## 已核对范围", "",
          f"- 规则图为 {layout['columns']} 列 × {layout['rows']} 行，共 {layout['lines']} 条线。原站实际命中 {coverage['observed_paths']} 种线型。",
          f"- 合并 {sum(bool(b['spins']) for b in audit['batches'])} 批，共 {len(audit['steps'])} 个付费起点。其中 {audit['closed_base_spins']} 个直接回到普通状态。特殊玩法的核对范围另列。",
          f"- 核对下注、中奖位置、倍率、分线金额和总奖，吻合 {audit['verified_steps']} 步。建模 {audit['training_steps']} 步，留出 {audit['holdout_steps']} 步（{audit['holdout_method']}）。",
          f"- 对应钱包回执吻合 {wallet.get('matched',0)}/{wallet.get('expected',0)}。此处仅统计上述付费起点。",
          f"- 原版画面 Spin 为 {checks.get('local_playable','pending')}，历史单局回放为 {checks.get('history','pending')}。完整检查见同目录《逐局验收.json》。"]
    if audit.get('battle_checks'):
        real=audit['battle_checks']['real']
        sim=audit['battle_checks']['synthetic']
        text.extend(["","## 对战玩法","",audit['battle_basis']['local_model'],
                     f"- {real['consistent']}/{real['openings']} 个起点符合当步进度与规则。按请求前步编号核对，跨步连续 {real['continuous']}/{real['linked']}。单步一致不能证明跨步连续。",
                     f"- 小游戏 {real['mini']} 步，双手势平局 {real['draw']} 步，附加实付 {real['paid']} 步。奖励操作 {len(real['actions'])} 步。差异 {len(real['differences'])} 项。",
                     f"- 本地构造了 {sim['pairs']} 种手势对、{sim['chains']} 条双方胜负路径、{sim['freeSpins']} 次免费旋转。这些测试只验证本地规则。"])
    if proof:
        text.append(f"- 另按原表构造 {len(proof['cases'])} 种连线组合和 {proof['full_screens']} 种满屏。人工盘面单列，不计入原站命中。")
    text.extend(["","## 仍需处理",""])
    for issue in audit['issues']:
        label='需要补抓' if issue['kind']=='needs_capture' else '转换器待适配'
        text.append(f"- **{label}**　{issue['reason']}")
    for item in audit.get('skipped',[]):
        text.append(f"- **人工跳过**　{item['reason']}")
    text.extend(["","## 同版批次","", "| 入场序号 | 归档起始行 | 计入 Spin | 有奖 | 重复 | 说明 |",
                 "|---|---|---|---|---|---|"])
    for b in audit['batches']:
        text.append(f"| {b['batch']} | {b.get('opening_row') or '—'} | {b['spins']} | {b['paid']} | {b['duplicate']} | {b.get('excluded') or ('仅补充建模' if b.get('supplemental') else '计入')} |")
    text.extend(["","逐步报告中 `batch` 对应上表，`archive_row` 对应原归档行号，`rule_sources` 给出原文、样式和图集的路径与摘要。",""])
    (product/'docs/普通局验收.md').write_text('\n'.join(text),encoding='utf8')


def deliver_manual(work, base, diagnosis, review, *, complete_engine=False, limited=False, baseline=None, defer=False, source=None):
    decisions=review.report() if review else dict(skipped=[],conditions=[])
    mode='base_lines' if limited else 'manual'
    label='普通局' if limited else '人工放行'
    product = work / 'product'
    raw = work / 'raw'
    product.mkdir(exist_ok=True)
    if not complete_engine:
        # raw 内只包含公开 GET 资源，已由 export_captured 校验、脱敏并转换；不交付 HAR 或原始会话。
        objects = raw / 'client'
        if not (objects / 'objects').is_dir() or not any((objects / 'objects').iterdir()):
            raise ValueError('尚无可以导出的已核验原版资源。请补抓该游戏实际加载的前端文件。')
        objects.rename(product / 'frontend')
        if (raw / 'offline-assets.json').is_file():
            contents = json.loads((raw / 'offline-assets.json').read_bytes())
            for asset in contents['assets']:
                asset['file'] = 'frontend/' + asset['file'].removeprefix('client/')
            save(product/'frontend/资源索引.json', contents)
    game = diagnosis['game']
    components = dict(frontend=True, calculation=complete_engine, launch_script=(product/'start.bat').is_file())
    audit = dict(diagnosis.get('audit',{}))
    audit.update(decisions, components=components, game=game, archiveRevision=diagnosis['archiveRevision'],
                 checks=diagnosis['checks'], delivery_mode=mode, publication_ready=False)
    if diagnosis.get('local_fixture'):
        audit['local_fixture'] = diagnosis['local_fixture']
    save(product/'docs/逐局验收.json', audit)
    if limited:
        write_base_notes(product,audit)
    save(product/'docs/转换结果.json', dict(game=game, status='base_lines' if limited else 'converted_with_skips', source_site='fp',
         archiveRevision=diagnosis['archiveRevision'], **decisions, components=components, issues=audit.get('issues',[]),publication_ready=False))
    files = []
    for file in sorted(product.rglob('*')):
        if file.is_symlink() or file.is_junction():
            raise ValueError('本地产物存在外部路径')
        if file.is_file():
            with file.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            files.append(dict(path=file.relative_to(product).as_posix(),bytes=file.stat().st_size,sha256=digest))
    save(product/(label+'清单.json'),dict(kind='local-base-lines' if limited else 'local-manual-export',
         game=game,components=components,issues=audit.get('issues',[]),
         publication_ready=False,round_evidence='docs/逐局验收.json',files=files,**decisions))
    from product_store import deliver
    return deliver(product,base.parent.parent,game,baseline,diagnosis['archiveRevision'],defer,source)
