"""值守用原窗号和录制批次请求刷新。仅操作本机工作台，不控制桌面焦点。"""
import argparse
import http.cookiejar
import json
import re
import urllib.error
import urllib.request


def pair(value):
    if not re.fullmatch(r"[0-9a-f]{32}/[0-9a-f]{32}", value):
        raise argparse.ArgumentTypeError("请使用 原窗号/录制批次，两个编号均为 32 位")
    window, batch = value.split("/")
    return dict(id=window, batch=batch)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--workspace", action="store_true", help="刷新整个录制页，必须列出全部原窗和对应批次")
    scope.add_argument("--save-workspace", action="store_true", help="维护前保存并关闭整组录制，必须列出所有窗号和批次")
    parser.add_argument("windows", nargs="+", type=pair)
    args = parser.parse_args()
    if not (args.workspace or args.save_workspace) and len(args.windows) != 1:
        parser.error("单窗恢复一次只能指定一个窗口")
    origin = "http://127.0.0.1:18118"
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    command = dict(scope="save-workspace" if args.save_workspace else "workspace" if args.workspace else "window", windows=args.windows)
    try:
        with client.open(origin + "/api/catalog", timeout=10) as response:
            json.load(response)
        request = urllib.request.Request(origin + "/api/capture/refresh", json.dumps(command).encode(),
                                         {"Content-Type":"application/json", "Origin":origin})
        with client.open(request, timeout=25) as response:
            result = json.load(response)
            if response.status != 202 or result.get("accepted") is not True or result.get("count") != len(args.windows):
                raise ValueError("未确认受理")
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"工作台拒绝刷新（HTTP {exc.code}）。核对服务版本、窗口和批次，禁止反复提交。") from None
    except (OSError, ValueError) as exc:
        raise SystemExit(f"未确认刷新结果（{type(exc).__name__}）。先核对原窗最新回包。") from None
    if args.save_workspace:
        print("已受理整组保存。请核对每窗原件归档、钱包和剩余进度，确认保存结束后再重启。")
    else:
        print("工作台已受理。请核对同窗的新入场、奖励步骤与钱包结算后再判断是否恢复。")


if __name__ == "__main__":
    main()
