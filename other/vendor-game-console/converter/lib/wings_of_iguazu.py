"""南美之翼三轴固定线。原版支付线图、赔付表和主脚本均按版本验真。"""
import hashlib
import json
import re
from io import BytesIO

from PIL import Image
from fixed_summoning_lines import require
from ways_engine import require_sample

FAMILY = "iguazu-macaw-lines"
GAPS = ["原厂抽样概率未核实。目前原件未覆盖二千倍封顶当步的拆账。"]
ROOT = "/1747549/"
SOURCES = {
    "script": ("assets/main/index.bec2e.js", "7066183433d9ee9b611a38cb2d3b16b66c80921cefa19d10fdddee5502eca7ec"),
    "paytable": ("c6c47eb601.9f325.json", "c18b94757304317303ac3560a66bea49829e5791fd7290ba3d860a60e499905f"),
    "line_css": ("e8c6519b34.baef4.css", "9a02af7491428abfbf4bf0f40737309a7bde3ef4f391131c041a64cc378ba712"),
    "line_image": ("80eb3cfb89.c381e.png", "64d1c90b574b5fd83361b98290a80a881521dae4e1aa263e99f77f047fcdd4f5"),
}


def matches(identity, wording):
    return identity==("wings-of-iguazu","v4") and all(s in wording for s in (
        "10 bet lines (fixed)", "increased by 2 for each Blue Macaw", "first and third reel will share",
        "with 10 free spins", "award 5 more free spins", "win multiplier is x2"))


def training_gaps(steps):
    checks = (
        (any(s["st"]==2 and s["nst"]==1 for s in steps),"免费局结清"),
        (any((s.get("fs") or {}).get("as")==5 for s in steps),"同局三枚 Scatter 追加五次"),
    )
    return ["请取得南美之翼"+label+"的原包。" for ok,label in checks if not ok]


def read_material(directory,manifest,sources,role):
    filename,sha = SOURCES[role]
    rows = [a for a in manifest["assets"] if a["path"]==ROOT+filename and a["source_sha256"]==sha]
    require(rows,"缺少本款原版 "+filename)
    raw = (directory/rows[0]["file"]).read_bytes()
    if role=="line_image":
        # 客户端导出会将原 PNG 无损重编码为 Adam7，这里核验原归档摘要及已知的完整解码像素。
        image=Image.open(BytesIO(raw))
        require(image.format=="PNG" and image.size==(62,740) and hashlib.sha256(image.convert("RGBA").tobytes()).hexdigest()
                =="a0e5c3749c8958b850a904001191f876d82c84395e09d4b3dc6ee3b92ac1f2cb","支付线图的像素与原件不符")
    else:
        require(hashlib.sha256(raw).hexdigest()==sha,"原版文件内容未通过核对 "+filename)
    if not any(r.get("role")=="iguazu_"+role for r in sources):
        sources.append(dict(path=ROOT+filename,sha256=sha,role="iguazu_"+role))
    return raw


def symbol_table(segment):
    sections=segment.get("segment_content",[])
    chart=[(cell["icon"]["img_src"][0],int(cell["value"])) for s in sections
           if s.get("id") in ("symbol_payout_table","symbol_payout_table_2") and s.get("type")=="topdown_table"
           for cell in s["content"] if "value" in cell]
    require([name for name,_ in chart]==["paytable_symbols "+n for n in ("h3","h2","h1","l4","l3","l2","l1")]
            and [v for _,v in chart]==[50,40,30,20,10,5,2],"原表顺序或赔率与本版主脚本不一致")
    return dict(chart)


def build_model(training,info,tables,directory,manifest,sources):
    gaps = training_gaps(training)
    require_sample(not gaps," ".join(gaps))
    require(info.get("mxl")==10 and info.get("maxwm")==2000,"本版注线数或最高派彩倍数不符")
    # 此版本 GameConstant.PAYOUT_VALUES 的下标 0 和 1 分别是 Wild、Scatter，后续七个是普通符号。
    read_material(directory,manifest,sources,"script")
    help_file = json.loads(read_material(directory,manifest,sources,"paytable"))
    chart=symbol_table(next((s for s in help_file.get("data",[]) if s.get("segment_id")=="symbol_payout"),{}))
    paytable={str(i):{"3":v} for i,v in enumerate(chart.values(),2)}
    css = read_material(directory,manifest,sources,"line_css").decode()
    image = Image.open(BytesIO(read_material(directory,manifest,sources,"line_image"))).convert("RGBA")
    require(image.size==(62,740),"支付线原图尺寸不符")
    tiles = {int(n):int(y) for n,y in re.findall(r"\.paytable_paylines\.pl(\d+)\{background-position:-1px -(\d+)px;",css)}
    require(set(tiles)==set(range(1,11)),"缺少原版支付线样式")
    lines = []
    for i in range(1,11):
        cells=[]
        for col,x in enumerate((11,31,51)):
            centers = (8,26,45,63) if col==1 else (16,36,56)
            lit=[idx for idx,y in enumerate(centers) if image.getpixel((x,tiles[i]+y))==(24,245,98,255)]
            require(len(lit)==1,"每条原版支付线必须在每轴高亮一个符号")
            cells.append(4*col+lit[0])
        lines.append(cells)
    require(len(set(map(tuple,lines)))==10,"原版支付线重复")
    reels=[]
    for stage in (1,2):
        boards=[s["orl"] for s in training if s["st"]==stage]
        require(boards,"缺少本模式的卷轴")
        reels.append([[board[4*col:4*col+4] for board in boards] for col in range(2 if stage==2 else 3)])
    return dict(schema=1,family=FAMILY,implementation="wings_of_iguazu",base_bet=10,width=3,height=4,
                max_win=2000,coins=info["cs"],levels=info["ml"],paytable=paytable,lines=lines,reel_sets=reels,
                win_thresholds=[info["wt"][k] for k in ("mw","bw","mgw","smgw")],
                flags={k:training[0][k] for k in ("pf","wt","wk")})


def compile_family(steps,gameinfo,tables,wording,split,directory,manifest,line_sources):
    from emitter import audit_native_steps
    model=build_model(steps[:split],gameinfo,tables,directory,manifest,line_sources)
    return model,audit_native_steps(model,steps,split)
