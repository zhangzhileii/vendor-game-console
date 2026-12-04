"""核对 FP 非 PG 厂商归档中的初始化及实际游戏回包，保留逐批证据。"""
from collections import Counter
from decimal import Decimal, InvalidOperation
import json
from urllib.parse import parse_qs, urlsplit

from reader import _body_path, _disk_body


def amount(value):
    if not isinstance(value, (int, str)) or isinstance(value, bool):
        raise ValueError
    number = Decimal(str(value).replace(",", ""))
    if not number.is_finite() or number < 0:
        raise ValueError
    return number


def classify(brand, endpoint, body):
    if brand == "PP":
        fields = parse_qs(body.decode("utf-8-sig"), max_num_fields=1024, keep_blank_values=True)
        if "def_s" in fields and ("paytable" in fields or "reel_set0" in fields):
            return "init", None
        if all(k in fields and len(fields[k])==1 for k in ("w", "tw", "s", "na", "c", "l")):
            if len(fields["s"][0].split(",")) < 3:
                raise ValueError
            # w 是这一步的奖金。tw 可能已经累加此前的奖励步骤。
            return "play", amount(fields["w"][0])
        if fields.get("na")==["s"] and "balance" in fields and "s" not in fields:
            return "settlement", None
    else:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError
        if brand == "RT":
            if endpoint=="settings" and data.get("success") is True and isinstance(data.get("result"),dict):
                return "init", None
        elif brand == "IGT":
            response = data.get("RGSResponse", {})
            if not isinstance(response, dict):
                raise ValueError
            if endpoint=="paytable" and isinstance(response.get("PaytableResponse"),dict):
                return "paytable", None
            logic = response.get("GameLogicResponse")
            if isinstance(logic,dict):
                if endpoint=="initstate":
                    return "init", None
                if endpoint=="play" and isinstance(logic.get("OutcomeDetail"),dict):
                    return "play", amount(logic["OutcomeDetail"].get("Payout"))
    return "unrecognized", None


def inspect(brand, root, sessions):
    prefixes = {"PP": "/uniapi/pp/", "IGT": "/uniapi/igt/gameservice/skb/", "RT": "/uniapi/rt/gameservice/game/"}
    routes = {"PP": {"gameservice"}, "IGT": {"initstate","paytable","play"}, "RT": {"settings","play","spin","bet"}}
    total = Counter()
    batches = []
    for index, rows in enumerate(sessions.values(),1):
        counts = Counter()
        witnesses = []
        for row in rows:
            path = urlsplit(row["url"]).path.lower().split(";",1)[0]
            endpoint = path.removeprefix(prefixes[brand])
            if not path.startswith(prefixes[brand]) or endpoint not in routes[brand] or row.get("method")!="POST":
                continue
            if row.get("status")!=200 or not row.get("body"):
                counts["missing_body"] += 1
                continue
            raw = _disk_body(_body_path(root,row["body"]),row["size"],row["sha256"])
            try:
                kind, win = classify(brand,endpoint,raw)
            except (ValueError, UnicodeError, InvalidOperation, RecursionError):
                kind, win = "unrecognized", None
            counts[kind] += 1
            if kind=="play":
                counts["paid"] += int(win>0)
                witnesses.append(dict(row=row.get("fp_row_id"),sha256=row["sha256"],payout=str(win)))
        total.update(counts)
        batches.append(dict(batch=index,counts=dict(counts),play=witnesses))
    return dict(protocol=brand,counts=dict(total),batches=batches)
