"""核对已归属目标游戏的原始旋转。独立记录抓取事实和计算引擎的验收状态。"""
from collections import Counter
from decimal import Decimal
import hashlib
import json

from pg_player_selection import CHOICES, capture_path, check_free_transition, check_monkey_cascade, check_round_action
from offline_samples import GAME, GameResponseError, _envelope, _num, _origin


def fixed_line_coverage(model, steps):
    families = {"standard-fixed-lines","fixed-lines-summoning-wild", "fixed-lines-paired-reel-bonus", "bidirectional-lines-held-wild", "fortune-ox-ten-lines", "jungle-fixed-lines-sticky-fruit", "emperor-fixed-lines-large-symbols", "vampire-fixed-lines-expansion"}
    if model.get("family") not in families:
        return None
    total = len(model["lines"])
    hits = Counter()
    for step in steps:
        for key, amount in (step.get("lw") or {}).items():
            if amount <= 0:
                continue
            line = int(key)
            # 此规则族以 N+线号表示同一原图上的反向派彩。
            if model["family"] == "bidirectional-lines-held-wild" and line > total:
                line -= total
            if not 1 <= line <= total:
                raise ValueError("已验算回包的中奖线号超出原版线图")
            hits[line] += 1
    return {"rule_paths":total, "observed_paths":len(hits), "payouts_by_path":dict(sorted(hits.items())),
            "unobserved_paths":[line for line in range(1,total+1) if line not in hits]}


def captured_rounds(rows, bundle):
    org, game, version = (bundle.get(k) for k in ("bootstrap_origin", "bootstrap_game", "bootstrap_version"))
    groups, seen, counts = {}, {}, Counter()
    expected = previous = None
    selections = 0
    for position, row in enumerate(rows, 1):
        try:
            host, path = _origin(row["url"])
        except ValueError:
            continue
        route = GAME.fullmatch(capture_path(path))
        if row["method"] != "POST" or host != org or not route or route.group(1, 2) != (game, version) or route[3].lower() != "spin":
            continue
        if row.get("_game_error") or row["status"] != 200:
            counts["rejected"] += 1
            continue
        try:
            si = _envelope(row)["si"]
            check_round_action(path,si)
            sid, parent = si["sid"], si["psid"]
            if not all(type(key) in (str, int) and str(key) for key in (sid, parent)):
                raise ValueError
            st, nst = si["st"], si["nst"]
            if type(st) is not int or type(nst) is not int or not isinstance(si["rl"], list) or not si["rl"]:
                raise ValueError
            keys = ("tb", "tw", "blb", "blab", "bl")
            if not all(_num(si.get(k)) for k in keys):
                raise ValueError
            stake, win, before, charged, after = (Decimal(str(si[k])) for k in keys)
        except GameResponseError:
            counts["rejected"] += 1
            continue
        except (OSError, TypeError, KeyError, ValueError):
            counts["unreadable"] += 1
            continue
        digest = hashlib.sha256(json.dumps(si["rl"],separators=(",",":")).encode()).hexdigest()
        signature = (parent, st, nst, stake, win, before, charged, after, digest)
        if game == 'shaolin-soccer' and version == 'v4' and st in (31,32):
            reward = {k:si.get(k) for k in ('ss','ias','fs','fstc','aw','ml','cs')}
            signature += (path,json.dumps(reward,sort_keys=True,separators=(',',':')),)
        if (game,version)==('queen-of-bounty','v2'):
            signature += (path,json.dumps(si,sort_keys=True,separators=(',',':')),)
        if (game,version)==("legendary-monkey-king","v4"):
            signature += (si.get("cascade_index"),)
        if sid in seen:
            counts["duplicate" if seen[sid] == signature else "conflicting_duplicate"] += 1
            continue
        seen[sid] = signature
        if (game,version)==("legendary-monkey-king","v4"):
            try:
                check_monkey_cascade(previous,si)
            except (ValueError,TypeError,KeyError):
                counts["out_of_sequence"] += 1
                previous = None
                continue
            previous = si
        if game == "shaolin-soccer" and version == "v4":
            try:
                check_free_transition(previous, si)
            except (ValueError, TypeError, KeyError):
                counts["out_of_sequence"] += 1
                continue
            previous = si
        if path in CHOICES:
            selections += 1
        if (st == 1 and (str(parent) != str(sid) or stake <= 0)) or (st != 1 and stake != 0):
            counts["invalid_round_stake"] += 1
        if st == 1 and expected is not None or st != 1 and expected != (str(parent),st):
            counts["out_of_sequence"] += 1
        expected = None if nst == 1 else (str(parent),nst)
        steps = groups.setdefault(str(parent), [])
        steps.append({"input_row": position, "state": st, "next": nst, "stake": float(stake), "payout": float(win),
                      "wallet_matches": abs(before-stake-charged)<=Decimal(".00001") and abs(charged+win-after)<=Decimal(".00001"),
                      "board_sha256":digest})
    rounds=[]
    for number, steps in enumerate(groups.values(),1):
        continuous=all(a["next"]==b["state"] and b["state"]!=1 for a,b in zip(steps,steps[1:]))
        rounds.append({"number":number, "closed":steps[0]["state"]==1 and steps[-1]["next"]==1 and continuous,
                       "steps":steps})
    closed = [r for r in rounds if r["closed"]]
    winning = sum(any(s["payout"]>0 for s in r["steps"]) for r in closed)
    return {"game":game,"protocol":version,"counts":dict(counts),"unique_steps":len(seen),
            **({"reward_selections":selections} if selections else {}),
            "closed_rounds":len(closed), "winning_closed_rounds":winning if closed else None,
            "zero_closed_rounds":len(closed)-winning if closed else None,"rounds":rounds}
