"""归档复验与共用转换路径。全部使用隔离目录和无身份样本。"""
from copy import deepcopy
from importlib import import_module
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"converter"))
import archive_recheck as checks
import archive_inputs as inputs
import engine_registry as registry
import pg_schema
import png_interlace
from compile_engine import read_rules
from paytable_layouts import column_layouts, line_labels, symbol_layout
from ways_engine import RuleGap


def row(icon, **rest):
    return dict(icon=dict(img_src=[icon]),**rest)


class Layouts(unittest.TestCase):
    def test_real_layout_variants_share_reader_without_merging_scatter(self):
        section=dict(id="symbol_payout",type="inline_table",content=[
            row("paytable_feature_localize s_wild_merge",desc=dict(string="Wild")),
            row("paytable_feature_localize s_scatter",value=dict(table=[{"3":"60"}])),
            row("paytable_symbols h1",value=dict(table=[{"5":"500"},{"3~4":"25"}]))])
        layout=symbol_layout(section)
        self.assertEqual(layout["prices"][0]["counts"],{"3":25,"4":25,"5":500})
        self.assertEqual(layout["descriptions"][0]["row"],1)
        self.assertEqual(layout["features"][0]["counts"],{"3":60})
        with TemporaryDirectory() as tmp:
            dest=Path(tmp)
            (dest/"table.json").write_text(json.dumps(dict(data=[dict(segment_id="symbol_payout",segment_content=[section])])))
            manifest=dict(entry=dict(path="/123/index.html"),assets=[
                dict(path="/123/table.json",file="table.json",output_bytes=900,source_sha256="a"*64)])
            tables,_,refs=read_rules(dest,manifest)
            self.assertEqual(tables,[[layout["prices"][0]["counts"]]])
            self.assertEqual(refs[0]["layouts"][0]["features"],layout["features"])
        for wrong in (section["content"][-1],row("paytable_symbols x",value="4"),row("unknown",desc={})):
            self.assertIsNone(symbol_layout(dict(section,content=section["content"]+[wrong])))
        with self.assertRaises(RuleGap):
            symbol_layout(dict(section,content=[row("paytable_symbols h1",value=dict(table=[{"3~4":2},{"4":9}]))]))

    def test_scalar_is_not_length_and_missing_rows_are_not_filled(self):
        section=dict(type="topdown_table",content=[row("paytable_wild_symbol",desc=dict(string="Wild")),
                                                  row("paytable_symbol jar",value="3")])
        self.assertEqual(symbol_layout(section)["prices"],[dict(icon="paytable_symbol jar",scalar=3,row=2)])
        section["content"].append(row("paytable_symbol broken",value="3x"))
        self.assertIsNone(symbol_layout(section))

    def test_line_number_requires_icon_label_and_contiguous_order(self):
        for prefix in ("paytable_paylines pl_","paytable_payline pl"):
            panel=dict(type="topdown_table",id="winning_bet_lines_img",
                       content=[row(prefix+str(i),value=str(i).zfill(2)) for i in range(1,21)])
            self.assertEqual(len(line_labels(panel)),20)
            self.assertIsNone(symbol_layout(panel))
            panel["content"][4]["value"]="04"
            self.assertIsNone(line_labels(panel))

    def test_real_registry_and_dependency_closure(self):
        templates=ROOT/"converter/lib/typescript"
        for name,spec in registry.REGISTRY.items():
            with self.subTest(module=name):
                if spec.get("match"):
                    self.assertEqual(import_module(name).FAMILY,spec["family"])
                if spec.get("emit") is False:
                    self.assertNotIn(spec["family"],registry.ENGINE_MODULES)
                    continue
                self.assertEqual(registry.ENGINE_MODULES[spec["family"]],name)
                sources=registry.engine_sources(templates,name)
                self.assertIn(name,sources)
                self.assertEqual("battle_gestures" in sources,name=="fixed_grid")

    def test_columns_preserve_repeated_section_ids_and_reject_overlap(self):
        part=dict(id="symbol_payout_table_1",type="column_table",core=dict(key=["15+"," 13 "]),
                  content=[dict(img_src="paytable_symbols a",value=["20","10"])])
        another=deepcopy(part)
        another["content"][0]["img_src"]="paytable_symbols b"
        segment=dict(segment_id="symbol_payout",segment_content=[part,another])
        layouts=column_layouts(segment)
        self.assertEqual([v["position"] for v in layouts],[1,2])
        self.assertEqual(layouts[0]["prices"][0]["counts"]["13"],10)
        self.assertEqual(layouts[0]["headers"][1]," 13 ")
        another["content"][0]["img_src"]="paytable_symbols a"
        with self.assertRaises(RuleGap):
            column_layouts(segment)
        part["core"]["key"]=["13+"," 13 "]
        with self.assertRaises(RuleGap):
            column_layouts(segment)

    def test_shared_blocker_is_one_development_item_only(self):
        item=dict(state="needs_adapter",phase="rules",gaps=["原表已有，待核对特殊玩法"])
        rows=[dict(game=g,results=[item,item]) for g in ("tes-1","tes-2")]
        rows.append(dict(game="tes-3",results=[dict(item,state="check_capture")]))
        self.assertEqual(checks.blockers(rows)[0]["games"],["tes-1","tes-2"])

    def test_ambiguous_mechanism_stops(self):
        hits={name:dict(match="identity") for name in ("a","b")}
        with patch.object(registry,"REGISTRY",hits),patch.object(registry,"import_module",
                side_effect=lambda name:SimpleNamespace(__name__=name,matches=lambda *_:True)):
            with self.assertRaisesRegex(RuleGap,"多个计算机制"):
                registry.select_native(("game","v4"),"",{})


class Recheck(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()

    def test_changed_inputs_discard_work_and_deterministic_failures_deduplicate(self):
        calls=[]
        def check():
            calls.append(1)
            raise RuleGap("格式待适配")
        def invoke(key,stable=True):
            return checks.compute(self.root,"deep",key,check,lambda:stable)
        key=dict(game="tes-1",scope="A",archive="a",adapter="b",wallet="c",parent=[("parent","tree")])
        self.assertEqual(invoke(key,False)["state"],"changed")
        self.assertEqual(invoke(key)["state"],"needs_adapter")
        self.assertTrue(invoke(key)["reused"])
        self.assertEqual(len(calls),2)
        record=next((self.root/"deep").glob("*.json"))
        data=json.loads(record.read_bytes())
        data["result"]["state"]="recalculated"
        record.write_text(json.dumps(data))
        self.assertFalse(invoke(key)["reused"])
        for field in key:
            self.assertFalse(invoke({**key,field:"changed"})["reused"])

    def test_scope_and_wallet_isolation(self):
        rows=[(3,"b","A","finished","w",None,"capture",1,1,10),
              (2,"c","B","removed","w",None,"capture",1,1,10),
              (1,"d","C","finished","w",None,"capture",0,1,20)]
        self.assertEqual(inputs.families(rows),["A"])
        self.assertEqual(inputs.families(rows+[(0,"x","D","failed","w",None,"c",1,1,500)]),["D","A"])
        def action(*states):
            return checks.next_action([dict(state=s) for s in states])
        self.assertEqual(action("check_capture","queued"),"review_sources")
        self.assertEqual(action("check_capture","needs_adapter"),"needs_adapter")
        self.assertEqual(action("check_capture","recalculated"),"partial")
        with self.assertRaises(ValueError):
            checks.deep(self.root,self.root,"tes-1",dict(scopes=["A"]),"C",self.root)
        file=inputs.wallets(self.root)[0]
        file.parent.mkdir(parents=True)
        db=sqlite3.connect(file)
        self.addCleanup(db.close)
        db.executescript("""CREATE TABLE wallets(window_id,player_name,game_id);
            CREATE TABLE receipts(player_name,bet_id,parent_bet_id,bet_units,win_units,balance_after,game_id);
            INSERT INTO wallets VALUES('w','p','1');""")
        before=inputs.wallet_key(self.root,"1")
        db.execute("INSERT INTO receipts VALUES('p',1,1,1,0,9,'2')")
        db.commit()
        self.assertEqual(inputs.wallet_key(self.root,"1"),before)
        db.execute("UPDATE receipts SET game_id='1'")
        db.commit()
        self.assertNotEqual(inputs.wallet_key(self.root,"1"),before)
        inventory=inputs.wallet_inventory(self.root)
        for game in ("1","2","3"):
            self.assertEqual(inventory(game),inputs.wallet_key(self.root,game))

    def test_bad_body_is_never_indexed_and_paths_are_redacted(self):
        folder=self.root
        (folder/"bodies").mkdir()
        (folder/"bodies/x").write_bytes(b"{}")
        row=dict(url="https://example.invalid/1/table.json",body="bodies/x",sha256="0"*64,status=200,method="GET")
        raw=json.dumps(dict(target_game=dict(site="tes-1",externalId="1",brand="PG"),
                           rows=[row,dict(row,body="bodies/../x")])).encode()
        (folder/"manifest.json").write_bytes(raw)
        index=inputs.panels(folder,inputs.digest(raw))
        self.assertEqual((index["errors"],index["panels"]),(2,[]))
        self.assertNotIn("private",checks.clean("错误 https://example.invalid/?token=private"))

    def test_concurrent_cold_header_is_read_once_and_revision_changes_refresh(self):
        from concurrent.futures import ThreadPoolExecutor
        from functools import lru_cache
        from time import sleep
        import fp_game_paths
        calls=[]
        @lru_cache(maxsize=4)
        def read(path,size,stamp):
            calls.append(size)
            sleep(.025)
            return (size,stamp,0)
        file=self.root/"manifest.json"
        file.write_bytes(b"{}")
        with patch.object(fp_game_paths,"_header",read),ThreadPoolExecutor(4) as pool:
            self.assertEqual({v[0] for v in pool.map(fp_game_paths.header,[self.root]*4)},{2})
            file.write_bytes(b"{ }")
            self.assertEqual(fp_game_paths.header(self.root)[0],3)
        self.assertEqual(calls,[2,3])

    def test_no_review_or_false_acceptance(self):
        with self.assertRaises(ValueError):
            checks.run.convert(None,None,{},object(),recheck_only=True)
        self.assertFalse(checks.LIMITS["publication_ready"])
        self.assertEqual(checks.LIMITS["browser"],"not_run")

    def test_script_declarations_are_reused_but_mutations_are_private(self):
        pg_schema._script_types.cache_clear()
        self.addCleanup(pg_schema._script_types.cache_clear)
        with patch.object(pg_schema,"declarations",side_effect=lambda s:dict(fields=[s])) as parse:
            one=deepcopy(pg_schema._script_types(b"a"))
            one["fields"].append("changed")
            self.assertEqual(pg_schema._script_types(b"a"),dict(fields=["a"]))
            self.assertEqual(pg_schema._script_types(b"b"),dict(fields=["b"]))
            self.assertEqual(parse.call_count,2)

    def test_png_fast_path_matches_original_decoder_and_preserves_palette(self):
        original=png_interlace.decode
        for mode in ("RGB","RGBA","P","L","1","I;16"):
            image=Image.new(mode,(23,17))
            if mode=="P":
                image.putpalette([i%256 for i in range(768)])
            for y in range(image.height):
                for x in range(image.width):
                    v=(31*x+17*y)%256
                    image.putpixel((x,y),tuple((v+i)%256 for i in range(len(mode))) if mode in ("RGB","RGBA") else v)
            buf=BytesIO()
            image.save(buf,format="PNG")
            raw=buf.getvalue()
            with patch.object(png_interlace,"decode",side_effect=lambda *a,**kw:original(*a)):
                expected=png_interlace.convert_png(raw)
            actual=png_interlace.convert_png(raw)
            self.assertEqual(actual,expected)
            self.assertEqual(actual[28],1)
            with Image.open(BytesIO(actual)) as decoded:
                self.assertEqual(decoded.tobytes(),image.tobytes())
                self.assertEqual(decoded.getpalette(),image.getpalette())
