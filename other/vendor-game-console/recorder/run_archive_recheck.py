"""先核验发布标记和只读快照，再从该快照加载复验程序。"""
import os
from pathlib import Path
import subprocess
import sys

from fp_adapter_snapshot import location, verify


def main():
    root = Path(__file__).resolve().parents[1]
    marker = root/"instance/worklist/verified-adapter-revision.txt"
    stamp = marker.read_text("ascii").strip()
    folder = location(marker, stamp)
    verify(folder, stamp)
    env = dict(os.environ, FP_RECHECK_WORKSPACE=str(root))
    env.pop("PYTHONPATH",None)
    return subprocess.call([sys.executable,"-B","-X","utf8",str(folder/"converter/archive_recheck.py"),
                            "--verified",*sys.argv[1:]],cwd=folder,env=env)


if __name__=="__main__":
    sys.exit(main())
