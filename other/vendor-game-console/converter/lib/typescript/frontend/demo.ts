import { existsSync, readFileSync, realpathSync, statSync } from "node:fs";
import { basename, isAbsolute, relative, resolve } from "node:path";
import * as p from "../../../../other/shared/compat/runtime.js";
import { BytesIO } from "../../../../other/shared/compat/platform.js";
import { check } from "../../../../other/shared/core.js";
import { GameService } from "../../../../other/shared/migrated/py/core/service.js";
import { create_registry } from "../../../../other/shared/migrated/py/games/catalog.js";
import { PlatformRoutes } from "../../../../other/shared/migrated/py/transport/http.js";
import { createAdapter } from "../adapters/__GAME_MODULE__.js";
import { clientProtocol as source } from "../fixtures/client-protocol.js";

const CLIENT = p.sourcePath("clients/" + source.code);
const Base = p.modules["http.server"].SimpleHTTPRequestHandler;
const method = (object: any, name: string, ...args: any[]) => p.call(p.attr(object, name), args);
const fn = (name: string, names: string[], impl: (...args: any[]) => any) => p.fn(name, { names, kwonly: [], defaults: {}, vararg: null, kwarg: null }, impl);
const query = (token: string) => "?" + new URLSearchParams({ mock: "1", l: "en", btt: "2", ops: token });

const Handler = p.cls("OriginalGameHandler", [PlatformRoutes, Base], {
  launch_game: fn("launch_game", ["self", "game_id", "language"], (self, gameId, language) => {
    const game = method(self.server.service.registry, "get", gameId);
    check(["zh", "en"].includes(language), "LANGUAGE_INVALID");
    const session = p.plain(method(self.server.service, "create_session"));
    const features = p.plain(game.config).supported_features;
    return p.from({ game_id: gameId, language, client_language: "en", launch_url: "/" + query(session.token), mode: "generated",
      ...(Array.isArray(features) ? { supported_features: features } : {}), expires_at: session.expires_at,
      balance_minor: session.balance_minor, currency: "DEMO", minor_unit: 100 });
  }),
  compatibility_post: fn("compatibility_post", ["self", "path", "body"], (self, path: string, body: Buffer) => {
    const data = self.server.pg.handle(path, body, self.headers.get("X-Local-Game-Session"));
    return method(self, "_json", 200, p.from(data));
  }),
  serve_assets: fn("serve_assets", ["self"], self => p.call(p.attr(Base, "do_GET"), [self])),
  send_head: fn("send_head", ["self"], self => {
    const url = new URL(self.path, "http://local");
    if (url.pathname === "/" || (url.pathname === source.entry && !url.searchParams.get("ops"))) {
      const destination = source.entry + (url.searchParams.get("ops") ? url.search : query(p.plain(method(self.server.service, "create_session")).token));
      method(self, "send_response", 302); method(self, "send_header", "Location", destination);
      method(self, "send_header", "Cache-Control", "no-store"); method(self, "end_headers"); return null;
    }
    if (Object.prototype.hasOwnProperty.call(source.publicGet, url.pathname) && !url.search) {
      return method(self, "_json", 200, p.from(source.publicGet[url.pathname]));
    }
    const requested = method(self, "translate_path", self.path);
    const rel = relative(resolve(CLIENT), requested), parts = rel.split(/[\\/]/);
    if (isAbsolute(rel) || rel.startsWith("..") || !(source.roots.includes(parts[0]) || (parts.length === 1 && ["local-bootstrap.js","local-frame-clock.js"].includes(parts[0]))) ||
        !existsSync(requested) || !statSync(requested).isFile()) { method(self, "send_error", 404); return null; }
    const actual = relative(realpathSync(CLIENT), realpathSync(requested));
    if (isAbsolute(actual) || actual.startsWith("..")) { method(self, "send_error", 404); return null; }
    if (basename(requested) === "index.js" && parts[0] === "shared") {
      const [bytes] = p.call(p.modules["py.adapters.pg.client_modules"].prepare_module, [readFileSync(requested)]);
      method(self, "send_response", 200); method(self, "send_header", "Content-Type", "application/javascript; charset=utf-8");
      method(self, "send_header", "Content-Length", String(bytes.length)); method(self, "end_headers"); return new BytesIO(bytes);
    }
    return p.call(p.attr(Base, "send_head"), [self]);
  }),
});

export const build_server = p.native(([port = 0, database = null, configuration = null]) => {
  const code = source.code;
  const registry = p.call(create_registry, [[code], p.from({ [code]: configuration ?? p.sourcePath("services/" + code + "/config/" + code + ".json") })]);
  const service = p.call(GameService, [database ?? p.sourcePath("services/" + code + "/data/games.sqlite3"), registry]);
  method(service, "ensure_local_demo");
  return { server_address: p.tuple(["127.0.0.1", port]), server_port: port, service_id: code, engine_mode: "generated-normal-features",
    handler: p.native(([context]) => p.call(Handler, [context, CLIENT])), service, pg: createAdapter(service), auth: p.from(source.auth) };
});
