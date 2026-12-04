"""核验旧 FP 汇总归档；显式指定 --apply 才在同一卷迁入 18118 项目。"""
import argparse
from pathlib import Path
import sys

from fp_game_archive import _validate_archive, game_directory, migrate_game
from fp_game_paths import DEFAULT_FP_ROOT, checked_directory, fp_catalog, fp_storage_root, plain_directory


def migrate(captures, destination, *, apply=False):
    captures = Path(captures).absolute()
    destination = fp_storage_root(destination)
    old = captures / 'fp-games'
    if not plain_directory(captures) or not checked_directory(captures, old):
        raise ValueError('请选择包含 fp-games 的旧 captures 目录。')
    if destination.is_relative_to(captures) or captures.is_relative_to(destination):
        raise ValueError('FP 项目目标与旧采集根目录不得相互嵌套。')
    pending = captures / '.fp-pending'
    if checked_directory(captures, pending) and any(pending.iterdir()):
        raise ValueError('旧录制仍有暂存批次，请在原录制器保存完成后重试。')
    plans = []
    catalog = fp_catalog()
    for brand in sorted(old.iterdir()):
        if not checked_directory(old, brand):
            raise ValueError('旧游戏库出现非目录或链接，已保留原件。')
        for game in sorted(brand.iterdir()):
            target = catalog.get(game.name)
            if not target or target['brand'] != brand.name or not checked_directory(old, game):
                raise ValueError('旧目录存在无法确认身份的 FP 游戏，已保留原件。')
            item = _validate_archive(game, target)
            final = game_directory(destination, target)
            if final.exists():
                raise ValueError(f'新旧归档均已存在，保留双方：{game}、{final}。')
            plans.append((target['site'], game, final, len(item['fp_archive']['session_ids'])))
    if apply:
        for game_id, _, _, _ in plans:
            migrate_game(captures, destination, game_id)
    return plans


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path, help='旧版的 captures 目录')
    parser.add_argument('--destination', type=Path, default=DEFAULT_FP_ROOT)
    parser.add_argument('--apply', action='store_true', help='确认执行已核验的同卷目录迁移')
    args = parser.parse_args()
    try:
        plans = migrate(args.source, args.destination, apply=args.apply)
    except (KeyError, OSError, ValueError, TypeError) as exc:
        sys.exit(f'迁移检查未通过：{exc}')
    for game_id, before, after, batches in plans:
        print(f'{game_id}（{batches} 份批次）  {before} → {after}')
    print(f'已迁移 {len(plans)} 款。' if args.apply else f'只读检查通过，待迁移 {len(plans)} 款。')
