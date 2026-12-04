"""欢乐嘉年华 80/v2 的原图线位、Wild 赔付和两次选炮免费局验算。"""
import hashlib
import re
from io import BytesIO

from pg_four_free import free_value
from symbol_ways import audit_step, decimal, paytable, require
from ways_engine import CaptureGap, RuleGap


RULES = ("/80/c9b38fb846.d66e9.json", "dfd66c6a14c0c2c55083a56b2bee128072b4a757fe252988e17f08bbb9279ffb")
TABLE = ("/80/e7848be353.577d4.json", "88e31911c201116e14ebdac79263ec1ccfb7483b9891a40b436ab2a1752be730")
STYLE = ("/80/0619e472b5.1d26b.css", "3c648b753457a7ade5e443be102ffcb49087947e0f4a6a245c77058931cb48c6")
ATLAS = ("/80/17abe80b46.fa33b.png", "b820f992bc2c8fd9fdf0f9331ddd90def5902262ee60c062c70e083350b04f18")


def lines_from_assets(directory, manifest):
    from PIL import Image

    def content(fingerprint):
        rows = [a for a in manifest["assets"] if a["path"] == fingerprint[0]]
        if not rows:
            raise CaptureGap("欢乐嘉年华缺少原版支付线素材 " + fingerprint[0])
        require(len(rows) == 1 and rows[0]["source_sha256"] == fingerprint[1], "欢乐嘉年华的原版线图版本待核对")
        row = rows[0]
        data = (directory / row["file"]).read_bytes()
        require(hashlib.sha256(data).hexdigest() == (row.get("sha256") or fingerprint[1]), "欢乐嘉年华线图正文摘要不符")
        return data

    style = content(STYLE).decode("utf-8")
    lines = {}
    with Image.open(BytesIO(content(ATLAS))) as original:
        require(original.size == (116, 1850), "欢乐嘉年华原版线图尺寸不符")
        image = original.convert("RGBA")
    for number, rules in re.findall(r"\.paytable_payline\.payline_(\d+)\{([^}]+)\}", style):
        offset = re.search(r"background-position:-(\d+)px -(\d+)px", rules)
        width = re.search(r"(?:^|;)width:(\d+)px", rules)
        height = re.search(r"(?:^|;)height:(\d+)px", rules)
        require(offset and width and height, "原版线图裁剪位置缺失")
        x, y = map(int, offset.groups())
        w, h = int(width[1]), int(height[1])
        require(w >= 10 and h >= 6 and x+w <= image.width and y+h <= image.height, "原版线图超出图集")
        cells = []
        for col in range(5):
            choices = []
            for row in range(3):
                cx, cy = x + (2*col+1)*w//10, y + (2*row+1)*h//6
                if all(image.getpixel((cx+dx, cy+dy)) == (255, 255, 255, 255)
                       for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                    choices.append(3*col + row)
            require(len(choices) == 1, "本款原图每轴应有唯一不透明白色中奖格")
            cells.append(choices[0])
        lines[str(int(number))] = cells
    require(set(lines) == set(map(str, range(1, 26))) and len({tuple(v) for v in lines.values()}) == 25,
            "欢乐嘉年华的 25 条支付线不完整")
    return lines


def line_payouts(step, lines, chart):
    board = step["rl"]
    require(len(board) == 15 and all(type(v) is int and 0 <= v <= 12 for v in board), "欢乐嘉年华盘面符号不符")
    fields = {k: {} for k in ("wp", "rwsp", "lwm", "lw")}
    for line, path in lines.items():
        winners = []
        for symbol, rates in chart.items():
            cells = []
            for pos in path:
                if board[pos] not in (int(symbol), 0):
                    break
                cells.append(pos)
            rate = rates.get(str(len(cells)))
            if rate is None or int(symbol) and all(board[pos] == 0 for pos in cells):
                continue
            wild = [pos for pos in cells if board[pos] == 0]
            multiple = 2 if wild else 1
            winners.append((rate * multiple, len(cells), rate, cells, wild))
        if winners:
            value, _, rate, cells, wild = max(winners)
            fields["wp"][line], fields["rwsp"][line] = cells, rate
            fields["lw"][line] = decimal(step["cs"]) * step["ml"] * value
            if wild:
                fields["lwm"][line] = {"wm": 2, "wp": wild}
    return fields


def check_step(step, previous, lines, chart):
    state, following = step["st"], step["nst"]
    check = (state, following)
    free = step.get("fs")
    require(free_value("circus_free", free, step), "选炮或免费局字段结构不符")
    if previous is None:
        if state != 1:
            raise CaptureGap("本段缺少同一父局的付费触发原件")
    else:
        require(previous["nst"] == state and state != 1, "同一父局的阶段不连续")
        require(step["cs"] == previous["cs"] and step["ml"] == previous["ml"], "免费奖励中途改变了投注档")
    if state == 1:
        scatters = step["rl"].count(1)
        require(scatters == step["sc"] and following == (31 if scatters >= 3 else 1), "散布符号与免费触发不符")
    elif state == 31:
        require(previous["sc"] == 3 and step["sc"] == 3, "四、五 Scatter 选炮仍缺对应实录")
    else:
        old = previous["fs"]
        fixed = ("fsn", "fsns", "fsni", "fsias") if state == 32 else ("fsn", "fsns", "fsni", "fsts", "fsml", "fsmls", "fsmli", "fsias")
        require(all(free[k] == old[k] for k in fixed), "同一奖励里选炮结果发生变化")
        if state == 2:
            require(step["rl"].count(1) == step["sc"], "免费盘面散布数不符")
            require(step["sc"] < 3, "免费再触发需要同父局实录核对")
            require(free["fss"] == old["fss"] - 1, "免费剩余次数没有逐步递减")
    fields = line_payouts(step, lines, chart) if state in (1, 2) else {k: {} for k in ("wp", "rwsp", "lwm", "lw")}
    for key, expected in fields.items():
        actual = step.get(key) or {}
        if key == "lw":
            actual = {k: decimal(v) for k, v in actual.items()}
        require(actual == expected, "原版支付线与回包 " + key + " 不符")
    amount = sum(fields["lw"].values(), decimal(0)) * (free["fsml"] if state == 2 else 1)
    require(decimal(step["tw"]) == amount == decimal(step["ctw"]), "本步派彩与原线位、Wild、免费倍率不符")
    require(decimal(step["aw"]) == amount + (decimal(previous["aw"]) if previous else 0), "同一父局累计派彩不符")
    if state == 2:
        require(decimal(free["fsaw"]) == decimal(previous["fs"]["fsaw"]) + amount, "免费累计派彩不符")
    require(step["_wallet_ok"], "回包内余额变化不符")
    return amount


def preflight(directory, manifest, steps, split, output, tables, rounds):
    from compile_engine import round_totals

    for ref, role in ((RULES, "rules"), (TABLE, "paytable")):
        seen = {(r["path"], r["sha256"]) for r in output["rule_sources"] if r.get(role) and r["path"].startswith("/80/")}
        if not seen:
            raise CaptureGap("欢乐嘉年华当前入场缺少原版" + ("规则" if role == "rules" else "赔付表"))
        require(seen == {ref}, "欢乐嘉年华规则或赔付表版本待核对")
    lines = lines_from_assets(directory, manifest)
    chart = paytable(tables, (0, *range(2, 13)))
    require(rounds["unique_steps"] == len(steps) and not any(rounds["counts"].get(k) for k in
            ("out_of_sequence", "invalid_round_stake", "conflicting_duplicate", "unreadable")), "父局关联、扣注或原回包顺序不一致")
    output.update(matched_family="circus-delight", partial_rule="25 条原线位、Wild 双倍、两次选炮、剩余次数与免费派彩",
                  fixed_rule_paths=len(lines), training_steps=split, holdout_steps=len(steps)-split,
                  steps=[], verified_steps=0)
    previous, closed = None, 0
    for i, step in enumerate(steps):
        try:
            amount = check_step(step, previous, lines, chart)
        except CaptureGap:
            raise
        except RuleGap as exc:
            raise RuleGap(f"欢乐嘉年华第 {i+1} 步：{exc}") from exc
        output["steps"].append(audit_step(i, split, step, amount, []))
        output["verified_steps"] += 1
        closed += int((step["st"], step["nst"]) == (2, 1))
        previous = step if step["nst"] != 1 else None
    output.update(free_feature_check={"closed_free": closed}, captured_rounds=round_totals(output["steps"]))
    if previous or any(not row["closed"] for row in rounds["rounds"]):
        raise CaptureGap("欢乐嘉年华父局尚未结清，请保留直到免费转回普通局的回包")
    raise RuleGap(f"欢乐嘉年华已复算 {len(steps)} 步，含 {closed} 段完整免费局。新盘生成、4/5 Scatter 选炮、免费再触发及原版试玩仍待验证。")

