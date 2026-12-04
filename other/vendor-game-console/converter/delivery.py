"""为已验收的本地游戏生成可离线核对的 GTT 源码交付清单。"""
import hashlib
import json
import os
from pathlib import Path
import stat


DELIVERY_NAME = 'GTT交付清单.json'


def write_delivery(staging_root, identity):
    root = Path(staging_root).resolve(strict=True)
    service = json.loads((root / 'instance/service.json').read_bytes())
    result = json.loads((root / 'docs/转换结果.json').read_bytes())
    audit = json.loads((root / 'docs/逐局验收.json').read_bytes())
    checked = audit.get('service_check', {})
    if (audit.get('typescript', {}).get('passed') is not True or checked.get('compute') != 'passed'
            or checked.get('auth') != 'passed' or not checked.get('playerSpin')):
        raise ValueError('GTT 交付清单需要通过 TypeScript 逐局复算、计算接口和玩家 Spin 接口验收。')
    capture = service['capture']
    code = service['id']
    if (not code or capture.get('code') != code or code not in service['games']
            or str(capture.get('externalId')) != str(identity['externalId'])
            or capture.get('brand') != identity['brand'] or result.get('game_code') != code
            or result.get('game', {}).get('id') != identity['id']):
        raise ValueError('GTT 服务描述与所选抓取游戏的编号或厂商不一致。')

    included = []
    def add(file):
        if getattr(file.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or file.is_symlink():
            raise ValueError('交付目录含外部链接：' + str(file.relative_to(root)))
        if file.is_dir():
            for item in sorted(file.iterdir(), key=lambda x: x.name):
                add(item)
        elif file.is_file():
            with file.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            included.append({'path': file.relative_to(root).as_posix(), 'bytes': file.stat().st_size, 'sha256': digest})
        else:
            raise ValueError('交付文件不可读：' + str(file.relative_to(root)))

    for required in ('frontend', 'backend', 'instance/config', 'instance/service.json',
                     'package.json', 'start.mjs', 'docs/逐局验收.json',
                     'docs/转换结果.json', 'docs/原版前端与协议.md'):
        add(root / required)
    history = root/'instance/history-profile.json'
    if history.is_file():
        add(history)
    if (root / 'start.bat').is_file():
        add(root / 'start.bat')
    paths = [item['path'] for item in included]
    if not any(p.startswith('frontend/') and p.lower().endswith(('.html', '.htm')) for p in paths):
        raise ValueError('交付目录缺少抓取的原版启动页。')
    if not any(p.startswith('backend/') and p.endswith('.ts') and not p.endswith('.d.ts') for p in paths):
        raise ValueError('交付目录缺少 TypeScript 游戏后端。')
    fingerprint = hashlib.sha256(json.dumps(included, ensure_ascii=False, sort_keys=True,
                                            separators=(',', ':')).encode('utf8')).hexdigest()
    manifest = {'schema': 1, 'kind': 'gtt-game-source', 'publication_status': 'pending',
                'source_site': result['source_site'], 'archive_revision': result['archiveRevision'],
                'capture_game_id': identity['id'], 'external_id': str(identity['externalId']),
                'provider_game_id': capture.get('providerGameId', str(identity['externalId'])),
                'brand': identity['brand'], 'name_zh': identity.get('name') or '',
                'name_en': identity.get('nameEn') or '', 'game_code': code,
                'service_profile': 'instance/service.json', 'round_evidence': 'docs/逐局验收.json',
                'verification': {'typescript_rounds': 'passed', 'local_compute': 'passed',
                                 'player_spin_http': 'passed', 'player_browser': 'pending',
                                 'gtt_wallet_integration': 'pending'},
                'source_sha256': fingerprint, 'files': included}
    if history.is_file():
        profile = json.loads(history.read_bytes())
        if (profile['game'] != code or profile['provider_game_id'] != str(manifest['provider_game_id'])
                or profile['protocol'] != 'pg-game-proxy-v2'):
            raise ValueError('历史协议描述与成品身份不一致')
        manifest['history_profile'] = 'instance/history-profile.json'
        manifest['verification']['history'] = profile['verification']
    target = root / DELIVERY_NAME
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    os.replace(temporary, target)
    return target
