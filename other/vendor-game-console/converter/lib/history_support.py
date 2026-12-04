"""生成成品时复用 GTT 协议代码和有版本证据的共享素材。"""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
FORMAT = ROOT/'other/shared/history-format.ts'
CLIENT = ROOT/'gateway/src/history-client.ts'
ASSETS = ROOT/'other/tooling/history/assets.mjs'


def run_node(args, data):
    out = subprocess.run(['node', *map(str, args)], cwd=ROOT, input=data.encode(),
                         capture_output=True, timeout=45)
    if out.returncode:
        raise ValueError('生成 History 失败。' + out.stderr.decode('utf8', 'replace')[-800:])
    return out.stdout.decode('utf8')


def adapter(text):
    marker = '// __HISTORY_IMPLEMENTATION__'
    if text.count(marker) != 1:
        raise ValueError('历史查询模板缺少唯一插入点')
    shared = FORMAT.read_text('utf8').replace('import { check } from "./core.js";', '')
    return text.replace(marker, shared + '\n' + (HERE/'typescript/frontend/history.ts').read_text('utf8'))


def local_client():
    # 在地址映射前安装，收到的是转换器转到同源后的实际请求。商户入口由平台网关注入。
    script = run_node(['-e', """
const ts=require('./other/tooling/node_modules/typescript');
const text=require('fs').readFileSync(0,'utf8').replace('export function historyClient','function historyClient');
const js=ts.transpileModule(text,{compilerOptions:{target:ts.ScriptTarget.ES2017,module:ts.ModuleKind.None}}).outputText;
if (!js.includes('function historyClient(') || /\\b(?:import|export)\\s/.test(js)) throw Error('客户端包含模块依赖');
process.stdout.write(js);
"""], CLIENT.read_text('utf8'))
    return '(function(){if(window.__GTT_MERCHANT__)return;\n'+script+'\nhistoryClient();})();\n'


def supplement(target, resources, routes, known, images):
    rows = [{'path':r['path'], 'sha256':r['sha256']} for r in resources]
    plan = json.loads(run_node([ASSETS], json.dumps(rows)))
    added = []
    for item in plan['missing']:
        name = item['path']
        anchor = next(r for r in resources if r['path']==item['anchor'])
        if not anchor['source'].endswith('/'+item['anchor']):
            raise ValueError('无法确定 History 脚本原始路径')
        url = anchor['source'][:-len(item['anchor'])]+name
        data = Path(item['file']).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != item['sha256'] or data[28] != 1:
            raise ValueError('共享图片在生成期间发生变化')
        path = target/name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as out:
            out.write(data)
        routes[url] = '/'+name
        known.add('/'+name)
        resources.append(dict(path=name,source=url,source_sha256=digest,sha256=digest,
                              source_size=len(data),size=len(data),history_shared=True))
        images.append(dict(source_path='/'+name,path=name,interlace_method=1,
                           before_bytes=len(data),after_bytes=len(data),shared=True))
        added.append(name)
    return dict(matched=plan['matched'],added=added)


def profile(protocol, assets):
    evidence = protocol['history']
    return dict(schema=1, protocol='pg-game-proxy-v2', game=protocol['code'],
                provider_game_id=str(protocol['gid']), local_unit=protocol['localUnit'],
                mapping=dict(round='round_id',step='sid',parent_field='psid'),
                format_sha256=hashlib.sha256(FORMAT.read_bytes()).hexdigest(),
                client_sha256=hashlib.sha256(CLIENT.read_bytes()).hexdigest(),
                original_samples={k:int(evidence.get(k,0)) for k in
                    ('summary_checks','history_checks','empty_summary_checks','empty_history_checks')},
                assets=assets, verification={k:'pending' for k in
                    ('menu','summary','list','dates','empty','pagination','transactions','native_replay',
                     'subrounds','relogin','merchant_reconciliation','refunds')})
