"""从 TES 官方游戏清单导入公开的游戏编号、厂牌、中英文名称。"""

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET
from zipfile import ZipFile


SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
HEADERS = ["平台代码", "游戏代码", "游戏名称", "中文名称", "创建时间"]


def string_value(node):
    return "".join(text.text or "" for text in node.iter(SHEET + "t"))


def row_values(row, shared):
    cells = {}
    for cell in row.findall(SHEET + "c"):
        coordinate = re.fullmatch(r"([A-Z]+)[1-9][0-9]*", cell.attrib["r"])
        if not coordinate:
            raise ValueError("无法识别单元格地址")
        value = cell.findtext(SHEET + "v", "")
        if cell.get("t") == "s":
            if not value.isascii() or not value.isdigit() or int(value) >= len(shared):
                raise ValueError("无效的共享字符串编号")
            value = shared[int(value)]
        elif cell.get("t") == "inlineStr":
            value = string_value(cell)
        if value.strip():
            cells[coordinate[1]] = value.strip()
    return cells


def read_catalog(source):
    games = []
    ids = set()
    brands = set()
    with ZipFile(source) as archive:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        sheets = {rel.get("Id"): rel.get("Target") for rel in relationships
                  if rel.get("Type", "").endswith("/worksheet") and rel.get("TargetMode") != "External"}
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            table = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            shared = [string_value(item) for item in table.findall(SHEET + "si")]
        for sheet in workbook.findall("./" + SHEET + "sheets/" + SHEET + "sheet"):
            brand = sheet.attrib["name"]
            if not brand or brand.casefold() in brands:
                raise ValueError(f"厂牌名称为空或重复：{brand}")
            brands.add(brand.casefold())
            target = sheets[sheet.attrib[REL + "id"]]
            path = PurePosixPath(target.lstrip("/") if target.startswith("/") else "xl/" + target)
            if path.parent != PurePosixPath("xl/worksheets"):
                raise ValueError(f"{brand} 工作表路径无效")
            root = ET.fromstring(archive.read(str(path)))
            rows = iter(root.findall("./" + SHEET + "sheetData/" + SHEET + "row"))
            header = next(rows, None)
            if header is None or row_values(header, shared) != dict(zip("ABCDE", HEADERS)):
                raise ValueError(f"{brand} 表头与官方清单格式不符")
            for row in rows:
                values = row_values(row, shared)
                if not values:
                    continue
                row_ref = f"{brand} 第 {row.get('r')} 行"
                if values.get("A") != brand or not values.get("C") or not values.get("D"):
                    raise ValueError(f"{row_ref} 厂牌或中英文名称缺失、不匹配")
                code = values.get("B", "")
                if not re.fullmatch(r"[0-9]+", code) or code in ids:
                    raise ValueError(f"{row_ref} 游戏代码无效或已重复：{code}")
                ids.add(code)
                games.append({"externalId": code, "brand": brand, "name": values["D"], "nameEn": values["C"]})
    if not games:
        raise ValueError("游戏清单为空")
    return games


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path)
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("tes-catalog.json"))
    args = parser.parse_args()
    if args.workbook.resolve() == args.output.resolve():
        parser.error("输入工作簿与输出文件须使用不同路径")
    games = read_catalog(args.workbook)
    content = '{"games":[\n' + ",\n".join(json.dumps(game, ensure_ascii=False) for game in games) + '\n]}\n'
    # 先验证整份官方清单，再原子替换现有目录。
    temp = NamedTemporaryFile(dir=args.output.parent, mode="wb", delete=False)
    temporary = Path(temp.name)
    try:
        with temp:
            temp.write(content.encode("utf-8"))
        os.replace(temporary, args.output)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"已导入 {len(games)} 款游戏、{len({game['brand'] for game in games})} 个厂牌。")


if __name__ == "__main__":
    main()
