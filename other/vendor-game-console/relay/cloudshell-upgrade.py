"""在 GTT 账号的 us-east-1 CloudShell 中执行版本化 ZIP。"""
import base64
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import sys
import time
import uuid
import zipfile


def main():
    def aws(*args):
        return json.loads(subprocess.check_output(["aws", *args, "--region", "us-east-1", "--output", "json",
            "--no-cli-pager"],text=True,stderr=subprocess.PIPE))
    groups=aws("ec2","describe-instances","--filters","Name=tag:Name,Values=GTT_GAME","Name=instance-state-name,Values=running")["Reservations"]
    ids = [i["InstanceId"] for g in groups for i in g["Instances"]]
    if len(ids) != 1:
        raise RuntimeError("必须恰好定位一个正在运行的 GTT_GAME，当前匹配 "+str(len(ids)))
    instance = ids[0]

    def execute(commands):
        result=aws("ssm","send-command","--instance-ids",instance,"--document-name","AWS-RunShellScript",
            "--comment","GTT capture relay v2","--parameters",json.dumps({"commands":["set -eu",*commands]}))
        cmd=result["Command"]["CommandId"]
        for _ in range(180):
            time.sleep(1)
            try:
                reply=aws("ssm","get-command-invocation","--command-id",cmd,"--instance-id",instance)
            except subprocess.CalledProcessError as e:
                if "InvocationDoesNotExist" in (e.stderr or ""):
                    continue
                raise RuntimeError(e.stderr or "SSM 查询失败") from None
            if reply["Status"] in ("Pending", "InProgress", "Delayed"):
                continue
            print(reply["StandardOutputContent"].strip())
            if reply["Status"] != "Success":
                raise RuntimeError(reply["StandardErrorContent"] or reply["Status"])
            return
        raise TimeoutError("SSM 命令仍待核对，命令编号 "+cmd)

    stage = "/var/backups/gtt-capture/v2-" + uuid.uuid4().hex
    print("目标 GTT_GAME，备份和核验记录保存在",stage, flush=True)
    with zipfile.ZipFile(sys.argv[0]) as release:
        manifest = json.loads(release.read("SHA256.json"))
        items = []
        for name in ("service.mjs","catalog.mjs","coordination.mjs","release-offline.mjs","game-identities.json","install-v2.py"):
            data=release.read(name)
            if hashlib.sha256(data).hexdigest() != manifest[name]:
                raise RuntimeError(name+" 摘要不符")
            items.append((name,data))
    execute(["test -d /opt/gtt-capture","test -f /etc/gtt-capture/config.json",
             "install -d -m 700 "+stage,"test -z \"$(ls -A "+stage+")\""])
    # 小块传输至同一台托管实例，无需创建 S3 桶或扩大角色权限。
    part_commands=[]
    for name,data in items:
        encoded=base64.b64encode(data).decode("ascii")
        for offset in range(0,len(encoded),10000):
            path=shlex.quote(stage+"/"+name)
            op=" > " if offset==0 else " >> "
            part_commands.append("printf '%s' "+shlex.quote(encoded[offset:offset+10000])+" | base64 -d"+op+path)
        part_commands.append("printf '%s\\n' "+shlex.quote(manifest[name]+"  "+stage+"/"+name)+" | sha256sum -c -")
    # 每个 SSM 请求低于命令文档大小限制。
    group=[]
    for line in part_commands:
        if sum(map(len,group))+len(line)>19000:
            execute(group);group=[]
        group.append(line)
    if group:
        execute(group)
    execute(["cd "+stage, "python3 install-v2.py"])


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        sys.exit(e.stderr or "AWS 命令失败")
