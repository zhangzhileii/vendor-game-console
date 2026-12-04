"""检验十线重转的指定盘面、规则匹配，以及新编号和历史产物的兼容性。"""
import json
import hashlib
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

LIB = Path(__file__).resolve().parents[1] / "converter/lib"
sys.path.insert(0, str(LIB))
import fortune_ox
from fortune_ox_evidence import FULL_RULE, LAYOUT_RULE, RESPIN_RULE, WIRE, rule_materials, specified_boards, symbol_names
from ways_engine import RuleGap


def model_with_new_ids():
    # 故意和十倍金牛使用不同盘面编号和赔率。十条线中有三条经过中轴顶格 4。
    model = {"family":fortune_ox.FAMILY, "implementation":"fortune_ox", "base_bet":10, "wild_id":13,
             "paytable":{13:{"3":80}, 7:{"3":12}, 2:{"3":5}}, "coins":[0.01, 0.1], "levels":[1, 4],
             "lines":[[0,4,8], [0,4,9], [0,4,10], [1,5,8], [1,5,9], [1,5,10],
                      [2,6,8], [2,6,9], [2,6,10], [2,7,10]],
             "reels":[[[7,2,7]], [[2,7,2,7]], [[2,7,2]]], "feature_sides":[2],
             "feature_middle":[[7,7,7,7],[7,2,7,2]], "paid_draws":2, "feature_draws":1, "tease_draws":0,
             "initial_counters":{"wc":0,"cwc":0}, "win_thresholds":[5,10,15,35], "flags":{},
             "full_screen_sampling":{"hits":0, "steps":25}}
    model["specified_boards"] = specified_boards(model)
    return model


def run_model(model, generate=False):
    script = r"""
        import {readFileSync} from "node:fs";
        import {registerHooks} from "node:module";
        registerHooks({resolve(s,c,n){return n(s==="./symbol_common.js" ? "./symbol_common.ts" : s,c)}});
        const engine = await import("./fortune_ox.ts");
        const cfg = JSON.parse(readFileSync(0,"utf8"));
        engine.validateRules(cfg);
        if(process.argv.includes("generate")){
          for (let i=0;i<2000;i++) {
            try {
              const round=engine.generateRound(cfg,String(i).padStart(32,"0"),{coin_minor:1,level:1});
              if(round.some(s=>s.im)) {console.log(JSON.stringify(round));break}
            } catch(e) { if(!e.message.includes("样本不足")) throw e; }
          }
        }
    """
    return subprocess.run(["node", "--input-type=module", "-e", script, *(["generate"] if generate else [])],
                          input=json.dumps(model), cwd=LIB/"typescript", capture_output=True, encoding="utf8", timeout=15)


class FortuneOxDerivation(unittest.TestCase):
    def test_rule_and_wire_match_are_both_required(self):
        text = " ".join([LAYOUT_RULE, "10 bet lines (fixed)", RESPIN_RULE, FULL_RULE])
        evidence = {"board_sizes":{12:23}, "states":{"1→1":22, "1→4":1},
                    "spin_fields":["st","nst","rl","tw","itw"]}
        self.assertTrue(fortune_ox.matches(("another-id","v4"), text, evidence))
        self.assertFalse(fortune_ox.matches(("fortune-ox","v2"), text, evidence))
        self.assertFalse(fortune_ox.matches(("fortune-ox","v4"), text.replace("by x10.", "by x100."), evidence))
        self.assertFalse(fortune_ox.matches(("fortune-ox","v4"), text, {**evidence,"states":{"1→99":1}}))
        self.assertFalse(fortune_ox.matches(("fortune-ox","v4"), text, {**evidence,"board_sizes":{15:23}}))

    def test_real_respin_must_open_and_close_consecutively(self):
        start = {"st":1, "nst":4, "fs":True, "tw":0, "tb":2}
        pending = {"st":4, "nst":4, "fs":True, "tw":0, "tb":0}
        end = {**pending, "nst":1, "tw":1}
        self.assertTrue(fortune_ox.has_closed_respin([start,pending,end]))
        for invalid in ([end], [start,pending], [start,{**start,"nst":1},end], [start,{**end,"tb":2}]):
            self.assertFalse(fortune_ox.has_closed_respin(invalid))

    def test_static_client_enum_controls_own_wild_and_normal_ids(self):
        enum = ("function(X){X[X['WILD']=13]='WILD',X[X['NONE']=1]='NONE',"
                "X[X['H1_PINE']=7]='H1_PINE',X[X['L1_ROSE']=2]='L1_ROSE';}(R=d['SYMBOL']||(d['SYMBOL']={})),"
                "d['SYMBOL_INFO']={'FIRST_SPECIAL_SYMBOL':R['WILD'],'LAST_SPECIAL_SYMBOL':R['WILD']}")
        self.assertEqual(symbol_names(enum), {"paytable_special_symbols":13, "h_pine":7, "l_rose":2})
        for bad in (enum.replace("=13]","=7]"), enum.replace("L1_ROSE","SCATTER"),
                    enum.replace("LAST_SPECIAL_SYMBOL':R['WILD']", "LAST_SPECIAL_SYMBOL':R['SCATTER']")):
            with self.assertRaises(RuleGap):
                symbol_names(bad)

    def test_materials_require_same_game_text_paytable_and_wire(self):
        assets = []
        sources = []
        rules = {"TestPayoutAndRulesShared":{
                    "BodyTrigger":"During any spin, the Test Feature may be randomly triggered while the reels are spinning.",
                    "BodyRespin":"During the Test Feature, " + RESPIN_RULE,
                    "BodyFull":FULL_RULE, "BodyLimit":"Stand a chance to win up to 800x of the total bet amount."},
                 "TestRules":{"GeneralRules1":"Test is a " + LAYOUT_RULE,
                              "GeneralRules2":{"value":"The game is played with 10 bet lines (fixed)."}}}
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            def save(name, doc):
                raw = json.dumps(doc).encode()
                (directory/name).write_bytes(raw)
                asset = {"path":"/123/"+name, "file":name, "output_bytes":len(raw),
                         "source_sha256":hashlib.sha256(raw).hexdigest()}
                assets.append(asset)
                return {"path":asset["path"], "sha256":asset["source_sha256"]}
            sources.append({**save("rules.json",rules),"rules":True})
            save("wild.json",{"TestPay":{"WildDescription":"Wild symbol substitutes for all symbols."}})
            chart = {"paytable_special_symbols":80,"h_pine":12,"l_rose":5}
            payout = {"data":[{"segment_id":"symbol_payout", "segment_content":[
                  {"type":"list","content":["TestPay.WildDescription"]}]}]}
            sources.append({**save("table.json",payout),"scalar_symbol_values":[chart]})
            fields = {k:{"id":i,"type":t} for k,(i,t) in WIRE.items()}
            manifest = {"entry":{"path":"/123/index.html"},"assets":assets}
            with patch("fortune_ox_evidence.game_constant_module", return_value=("constants","script",{})), \
                 patch("fortune_ox_evidence.symbol_names", return_value={"paytable_special_symbols":13,"h_pine":7,"l_rose":2}), \
                 patch("fortune_ox_evidence.declarations", return_value={"SlotCommonResponse":{"fields":fields}}):
                wild, amounts = rule_materials(directory,manifest,deepcopy(sources))
                self.assertEqual((wild,amounts[13]), (13,{"3":80}))
                chart["paytable_special_symbols"] = 100
                with self.assertRaisesRegex(RuleGap,"最高倍数"):
                    rule_materials(directory,manifest,deepcopy(sources))
                chart["paytable_special_symbols"] = 80
                fields["im"]["id"] += 1
                with self.assertRaisesRegex(RuleGap,"协议版本"):
                    rule_materials(directory,manifest,deepcopy(sources))
                fields["im"]["id"] -= 1
                rules["TestPayoutAndRulesShared"]["BodyFull"] = FULL_RULE.replace("x10.", "x100.")
                assets.pop(0)
                sources[0] = {**save("rules.json",rules),"rules":True}
                with self.assertRaisesRegex(RuleGap,"规则正文"):
                    rule_materials(directory,manifest,deepcopy(sources))

    def test_fixed_expectations_cover_wilds_and_one_wrong_cell(self):
        model = model_with_new_ids()
        cases = model["specified_boards"]
        self.assertEqual([v["expected"]["payout_minor"] for v in cases], [500,1200,8000,20000,35])
        self.assertEqual(cases[-1]["expected"]["winning_lines"], list(range(4,11)))
        result = run_model(model)
        self.assertEqual(result.returncode, 0, result.stderr)
        for field, value in [("payout_minor", 201), ("full",False), ("line_factor",11)]:
            bad = deepcopy(model)
            bad["specified_boards"][0]["expected"][field] = value
            self.assertNotEqual(run_model(bad).returncode, 0)

    def test_historical_engine_and_new_round_generation(self):
        model = model_with_new_ids()
        result = run_model(model, generate=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout, "训练中零次满屏时仍应能生成满屏并进入实际结算")
        round_steps = json.loads(result.stdout)
        self.assertEqual(round_steps[0]["nst"], 4)
        self.assertTrue(round_steps[-1]["im"])
        self.assertTrue(all(s["tb"] == 0 for s in round_steps[1:]))
        self.assertGreater(round_steps[-1]["tw"], 0)
        self.assertEqual(round_steps[-1]["nst"], 1)
        for field in ["wild_id", "specified_boards", "full_screen_sampling"]:
            model.pop(field)
        self.assertEqual(run_model(model).returncode, 0)


if __name__ == "__main__":
    unittest.main()
