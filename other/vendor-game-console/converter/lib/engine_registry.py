"""Python 识别、TypeScript 验算和成品导出共用一份机制登记。"""
import json
import re
from importlib import import_module
from pathlib import Path

from ways_engine import RuleGap


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise RuleGap("计算机制登记重复")
    return dict(pairs)


REGISTRY = json.loads((Path(__file__).with_name("typescript") / "engine-registry.json").read_bytes(),
                      object_pairs_hook=unique)
ENGINE_MODULES = unique([(spec["family"], name) for name, spec in REGISTRY.items() if spec.get("emit", True)])


def select_native(identity, wording, evidence):
    signatures = {"identity": (identity, wording), "evidence": (evidence, wording),
                  "identity_evidence": (identity, wording, evidence)}
    hits = []
    for name, spec in REGISTRY.items():
        if "match" not in spec:
            continue
        module = import_module(name)
        if module.matches(*signatures[spec["match"]]):
            hits.append(module)
    if len(hits) > 1:
        raise RuleGap("同一原版同时匹配多个计算机制，请核对身份、状态和规则 " +
                      "、".join(m.__name__ for m in hits))
    return hits[0] if hits else None


# 模板只使用静态相对模块。共享平台代码继续由现有构建流程提供。
LOCAL = re.compile(r"""(?:\bfrom\s*|\bimport\s*(?:\(\s*)?)['"]\./([^'"]+)['"]""", re.M)


def engine_sources(templates, family):
    if family not in REGISTRY or REGISTRY[family].get("emit") is False:
        raise RuleGap("引擎未登记为可导出")
    sources, todo = {}, ["engine"]
    while todo:
        name = todo.pop()
        if name in sources:
            continue
        source = (templates / (name + ".ts")).read_text(encoding="utf8")
        if name == "engine":
            source = source.replace("./reel_ways.js", "./" + family + ".js")
        sources[name] = source
        for ref in LOCAL.findall(source):
            if not re.fullmatch(r"[a-z][a-z0-9_]*\.js", ref):
                raise RuleGap("未支持的引擎模板依赖 " + ref)
            todo.append(ref[:-3])
    if family not in sources:
        raise RuleGap("生成入口没有引用所选计算机制")
    return sources
