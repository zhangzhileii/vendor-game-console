"""超市大血拼 v2：用同款符号表重算原局、掉落及免费奖励的过账顺序。"""
from decimal import Decimal

from symbol_ways import decimal, require

RULES_SHA = "474952fe7e2b520521967a437cb03b59611ba16dcd0d76fd598b4fa83a60b07b"
TABLE_SHA = "3d7c1d2e2c2d98a3498b3ed5b7d021f7ca20557907dcdca476d85cffc6e18770"
CLIENT_SHA = "34ef77e53cb6f73e8e0bc6a3bd739db84ae06a074f166ff3a2aceb295cc82798"


def assert_sources(manifest, sources):
    fingerprints = {item["sha256"] for item in sources}
    require({RULES_SHA, TABLE_SHA} <= fingerprints, "超市大血拼原版规则或赔付表已经换版")
    require(any(item.get("source_sha256") == CLIENT_SHA for item in manifest["assets"]),
            "超市大血拼未取得已核对版本的原版主脚本")


def symbol_display(icon, count, rate, stake, amount):
    # 同一投注档的三个原版显示值与该步实际派彩不同，不能将显示值用于过账。
    if rate != 50:
        return float(amount)
    require(stake == (Decimal(".01"), 10) and (icon, count) in {(3, 9), (4, 10), (6, 12)},
            "超市大血拼此档 50 倍逐符号显示值缺少同款原包")
    return 1


def mark_transition(step, previous):
    board, phase = step["rl"], step["st"]
    is_free = phase in (21, 22)
    low, high = (5, 50) if is_free else (2, 5)
    marks = step.get("sm") or {}
    positions = {j for j, symbol in enumerate(board) if symbol == 90}
    require(set(marks) == {str(j) for j in positions} and
            all(type(value) is int and low <= value <= high for value in marks.values()),
            "超市大血拼倍数格的位置或数值与盘面、阶段不符")
    new_marks = set(positions)
    if phase in (4, 22):
        before, removed = previous["rl"], set(previous["wpl"])
        fills, old_marks = {}, previous["sm"] or {}
        for column in range(6):
            start = 6 * column
            kept = [j for j in range(start, start + 6) if j not in removed]
            fill_count = 6 - len(kept)
            if fill_count:
                fills[str(column)] = board[start:start + fill_count]
            require([before[j] for j in kept] == board[start + fill_count:start + 6],
                    "超市大血拼掉落后保留符号与前一步的消除位置无法衔接")
            for offset, j in enumerate(kept):
                if before[j] == 90:
                    target = start + fill_count + offset
                    require(marks[str(target)] == old_marks[str(j)], "超市大血拼掉落后原有倍率格被改写")
                    new_marks.remove(target)
        require(step.get("cls") == fills and step.get("bsm") == previous.get("sm"),
                "超市大血拼掉落补位符号或上一步倍率位置与原盘不符")
    else:
        require(step.get("cls") is None and step.get("bsm") is None, "超市大血拼新盘含未清空的掉落资料")
    expected_new = sorted(new_marks) if marks else None
    require(step.get("nmk") == expected_new, "超市大血拼新出现的倍率位置无法还原")
    return max(1, sum(marks.values()))


class Settlement:
    def __init__(self):
        self.previous = None
        self.cascade_base = Decimal(0)
        self.round_win = Decimal(0)
        self.free_win = Decimal(0)
        self.counters = {}

    def settle(self, step, table):
        phase, board = step["st"], step["rl"]
        require(phase in (1, 4, 21, 22) and len(board) == 36 and
                all(type(icon) is int and (1 <= icon <= 11 or icon == 90) for icon in board)
                and step.get("orl") == board, "超市大血拼盘面、原始盘面或状态需要核对")
        previous = self.previous
        if phase == 1:
            require(previous is None or previous["nst"] == 1, "超市大血拼上一局仍有未结束的奖励")
            self.round_win = self.free_win = Decimal(0)
            self.counters = {}
        else:
            require(previous is not None and previous["nst"] == phase and
                    step.get("_same_parent", "psid" in step and step["psid"] == previous.get("psid")) and
                    (step["cs"], step["ml"]) == (previous["cs"], previous["ml"]),
                    "超市大血拼掉落或免费步骤缺少同一局的前序、投注档")
            self.counters[str(phase)] = self.counters.get(str(phase), 0) + 1
        if phase in (1, 21):
            self.cascade_base = Decimal(0)
        stake = decimal(step["cs"]), step["ml"]
        unit = stake[0] * stake[1]
        symbols, counts, rates, displays = {}, {}, {}, {}
        for icon, chart in table.items():
            cells = [j for j, symbol in enumerate(board) if symbol == icon]
            count = len(cells)
            if count < 8:
                continue
            key = str(icon)
            rate = chart[str(min(count, 15))]
            symbols[key], counts[key], rates[key] = cells, count, rate
            displays[key] = symbol_display(icon, count, rate, stake, unit * rate)
        earned = unit * sum(rates.values())
        self.cascade_base += earned
        multiplier = mark_transition(step, previous)
        amount = Decimal(0) if rates else self.cascade_base * multiplier
        self.round_win += amount
        free = phase in (21, 22)
        if free:
            self.free_win += amount
        scatters = board.count(1)
        free_progress = None
        if free:
            before = previous["fs"]
            require(isinstance(before, dict), "超市大血拼免费步骤缺少同局触发")
            require(scatters < 2, "超市大血拼免费局出现至少两个 Scatter，需核对加五次的发放步骤及后续余额")
            remaining = before["s"] - int(phase == 21)
            require(remaining >= 0, "超市大血拼免费次数已用完")
            free_progress = {"s": remaining, "ts": before["ts"], "as": 0, "aw": float(self.free_win)}
            next_state = 22 if rates else (21 if remaining else 1)
        elif rates:
            next_state = 4
        elif scatters >= 3:
            times = 10 + (scatters - 3) * 2
            free_progress = {"s": times, "ts": times, "as": 0, "aw": 0}
            next_state = 21
        else:
            next_state = 1
        bet = unit * 20 if phase == 1 else Decimal(0)
        fields = dict(wp=symbols or None, wsc=counts or None, rwsp=rates or None, sw=displays or None,
                      wpl=sorted(j for cells in symbols.values() for j in cells) or None,
                      tm=multiplier, sc=scatters, nst=next_state, fs=free_progress,
                      fstc=dict(self.counters) or None, tb=float(bet), tbb=float(bet), np=float(amount-bet),
                      aw=float(self.round_win), ssaw=float(amount), lwa=0 if rates else float(self.cascade_base),
                      ctw=float(earned if rates else self.cascade_base * (multiplier-1)),
                      afw=float(self.cascade_base) if rates else 0,
                      cwc=int(bool(amount)), pcwc=int(phase == 22 and bool(amount)), ge=[2 if phase == 21 else 1, 11])
        self.previous = step
        return fields, amount
