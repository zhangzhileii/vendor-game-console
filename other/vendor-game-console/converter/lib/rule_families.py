"""按同版玩法文案和回合结构选择引擎。离线产物只带使用的规则模块。"""
from importlib import import_module

from ways_engine import RoundGenerator, RuleGap


from engine_registry import REGISTRY

IMPLEMENTATIONS = {name: tuple(spec["python"]) for name,spec in REGISTRY.items() if "python" in spec}


def select(evidence, wording):
    candidates = []
    for name in IMPLEMENTATIONS:
        module = import_module(name)
        if module.matches(evidence, wording):
            candidates.append(module)
    if len(candidates) > 1:
        raise RuleGap("多个计奖机制同时匹配，需核对玩法与状态后再生成")
    return candidates[0] if candidates else None


def runtime_files(model):
    name = model.get("implementation")
    if not name:
        return []
    if name not in IMPLEMENTATIONS:
        raise RuleGap("本机未登记此玩法的计算模块")
    return [item + ".py" for item in (name, *IMPLEMENTATIONS[name])]


def generate(model, seed, coin, level):
    if not model.get("implementation"):
        return RoundGenerator(model, seed).generate(coin, level)
    runtime_files(model)
    return import_module(model["implementation"]).generate(model, seed, coin, level)
