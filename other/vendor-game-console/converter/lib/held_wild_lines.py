"""从原版固定线图和财神重转回包识别行、列扩展以及两端支付。"""
import json
from pathlib import Path
import subprocess

from fixed_summoning_lines import _paylines, require
from symbol_ways import audit_step
from ways_engine import RuleGap, require_sample

FAMILY = "bidirectional-lines-held-wild"
GAPS = ["重转使用原版双向支付线和已观察的行列扩展。各轴按本地权重抽取，原厂概率及 RTP 未核实。"]


def matches(evidence, wording):
    return ({"rn","rs","orl","wp","rwsp"} <= set(evidence.get("spin_fields", ()))
            and all(text in wording for text in ("Lucky Caishen", "Success Caishen", "respin",
                "15 bet lines (fixed)", "from the rightmost reel to left")))


def compile_family(steps, gameinfo, tables, wording, split, *, directory, manifest, line_sources=None):
    train=steps[:split]
    require(gameinfo.get("mxl")==15 and tables and all(t==tables[0] for t in tables)
            and all(len(s["rl"])==15 for s in steps), "双向支付线的盘面或赔付表不一致")
    types, replacements = {}, set()
    for s in train:
        feature=s.get("rs") or {}
        for event in feature.get("wi",[]):
            i=event["gp"]
            kind=event["gt"]
            before=feature["or"]
            if event["wp"]==list(range(i//3*3,i//3*3+3)):
                axis="column"
            elif event["wp"]==[3+i%3,6+i%3,9+i%3]:
                axis="row"
            else:
                raise RuleGap("财神扩展位置与原始盘面行列不符")
            profile={"icon":before[i],"type":kind}
            require(types.setdefault(axis,profile)==profile, "行列扩展与符号编号不能唯一对应")
            replacements.update(s["rl"][pos] for pos in event["wp"])
    require_sample(set(types)=={"row","column"}, "请分别补抓横向和纵向财神扩展的前后盘面")
    require(len(replacements)==1, "财神扩展后的 Wild 符号不能唯一对应")
    wild=replacements.pop()
    normal=sorted({n for s in train for n in s["rl"]}-{wild,types["row"]["icon"],types["column"]["icon"]})
    require(len(normal)==len(tables[0]),"普通符号编号与赔付表不能逐项核对")
    bases=[(s.get("rs") or {}).get("or",s["rl"]) for s in train if s["st"]==1]
    model={"schema":1,"family":FAMILY,"implementation":"held_wild_lines","width":5,"height":3,"base_bet":15,
           "expansions":types,"wild":wild,"lines":_paylines(directory,manifest,5,3,15,sources=line_sources),
           "paytable":dict(zip(map(str,normal),tables[0])),"coins":gameinfo["cs"],"levels":gameinfo["ml"],
           "win_thresholds":[gameinfo["wt"][k] for k in ("mw","bw","mgw","smgw")],
           "pools":[[b[c*3:c*3+3] for b in bases] for c in range(5)],
           "flags":{k:train[0][k] for k in ("wk","wt","wid","imw","it","pf","fs") if k in train[0]}}
    validator=Path(__file__).with_name("typescript")/"verify-rules.mjs"
    run=subprocess.run(["node",str(validator),"--stdin","--capture-audit"], text=True, encoding="utf8",
                       capture_output=True, timeout=90, input=json.dumps({"model":model,"steps":steps,"split":split}))
    require(run.returncode==0,"双向固定线计算模块未通过原版回合结构检查")
    results=json.loads(run.stdout)
    require(len(results)==len(steps),"双向固定线逐步验算输出不完整")
    return model,[audit_step(i,split,s,results[i]["payout"],results[i]["differences"]) for i,s in enumerate(steps)]
