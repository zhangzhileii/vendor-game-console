"""通过录制器、规则与工作台回归后，通知仍在运行的窗口使用此版转换器。"""
from pathlib import Path
import subprocess
import sys

from fp_live_revision import MARKER, source_digest
from fp_adapter_snapshot import activate


def main():
    root = Path(__file__).resolve().parents[1]
    revision = source_digest()
    for pattern in ("test_archive_recheck.py", "test_fixed_grid.py", "test_incremental.py", "test_menu_resources.py",
                    "test_gemstones_fields.py", "test_shark_bounty_marks.py", "test_spirited_fields.py",
                    "test_fp_adapter_snapshot.py", "test_fp_protocol_evidence.py", "test_fp_shaolin_selection.py", "test_adapter_recheck_wait.py",
                    "test_converter_preflight.py", "test_fp_shaolin_independent.py", "test_doomsday_audit.py",
                    "test_conversion_acceptance.py", "test_fp_sample_selection.py",
                    "test_free_reentry_counts.py", "test_reel_multiplier_progress.py", "test_mahjong_ways.py", "test_phoenix_rises.py", "test_treasures_of_aztec.py", "test_circus_delight.py",
                    "test_jurassic_progress.py", "test_fp_dynamic_finish.py",
                    "test_fp_startup_progress.py", "test_fp_paid_reward.py"):
        if not (root/"recorder"/pattern).is_file():
            raise RuntimeError("缺少适配回归测试 "+pattern)
        subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "unittest", "discover", "-s", "recorder", "-p", pattern],
                       cwd=root, check=True)
    subprocess.run(["node", "--test", "archive-recheck.test.mjs", "dynamic-spin.test.mjs", "spin-runs.test.mjs", "worklist.test.mjs"],
                   cwd=root, check=True)
    if source_digest() != revision:
        raise RuntimeError("测试期间源码有变动，请重新复验。")
    activate(root, MARKER, revision)
    print("已发布适配版本", revision)


if __name__ == "__main__":
    main()
