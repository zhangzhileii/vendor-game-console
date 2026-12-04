import * as p from "../../../compat/runtime.js";
import { GameEngine } from "../../../../engine/engine.ts";
export const definitions = { "__GAME_CODE__": {factory: GameEngine, metadata:{category:"slots",interaction:"request_steps"}} };
export const create_registry = p.native(([ids = null, configs = null], kwargs) => { configs = kwargs.configs ?? configs; const selected = ids ?? Object.keys(definitions); if (!selected.length || new Set(selected).size !== selected.length)
    throw new p.ValueError("Explicit unique game selection required"); if (configs)
    for (const id of p.iter(configs))
        if (!selected.includes(id))
            throw new p.ValueError("Configuration for unselected game " + id); const games = new Map(); for (const id of selected) {
    if (!definitions[id])
        throw new p.ValueError("Unknown game " + id);
    const path = configs ? p.call(p.attr(configs, "get"), [id]) : null;
    games.set(id, p.call(definitions[id].factory, [path]));
} return { games: () => [...games.values()], get: (id) => { if (!games.has(id))
        throw p.call(p.modules["py.core.contracts"].ServiceError, ["GAME_NOT_FOUND", "Unknown game", 404]); return games.get(id); }, catalog: () => [...games].map(([id, g]) => p.from({ ...definitions[id].metadata, id, title: p.attr(g, "title"), engine_version: p.attr(g, "version"), ruleset_id: p.attr(g, "ruleset_id") })) }; });
