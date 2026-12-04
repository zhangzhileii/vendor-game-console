// Migrated from py/transport/http.py. Runtime is Node.js only.
import * as __rt from "../../../compat/runtime.js";
const __file__ = __rt.sourcePath("py/transport/http.py");
export let APIHandler, BaseHTTPRequestHandler, PlatformRoutes, ServiceError, json, logging, parse_qs, urlsplit;
json = __rt.modules["json"];
logging = __rt.modules["logging"];
BaseHTTPRequestHandler = __rt.attr(__rt.modules["http.server"], "BaseHTTPRequestHandler");
parse_qs = __rt.attr(__rt.modules["urllib.parse"], "parse_qs");
urlsplit = __rt.attr(__rt.modules["urllib.parse"], "urlsplit");
ServiceError = __rt.attr(__rt.modules["py.core.contracts"], "ServiceError");
PlatformRoutes = __rt.cls("PlatformRoutes", [], { "server_version": "LocalGameServer/1.0", "log_message": __rt.fn("log_message", { names: ["self", "format"], kwonly: [], defaults: {}, vararg: "args", kwarg: null }, function (self, format, args) { __rt.call(__rt.attr(logging, "info"), ["%s %s", __rt.call(__rt.attr(self, "address_string"), [], __rt.kw([])), __rt.bin("Mod", format, args)], __rt.kw([])); return null; }), "_json": __rt.fn("_json", { names: ["self", "status", "data"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self, status, data) {
        let body;
        body = __rt.call(__rt.attr(__rt.call(__rt.attr(json, "dumps"), [data], __rt.kw([["ensure_ascii", false], ["allow_nan", false]])), "encode"), [], __rt.kw([]));
        __rt.call(__rt.attr(self, "_response"), [status, body, "application/json; charset=utf-8"], __rt.kw([]));
        return null;
    }), "_response": __rt.fn("_response", { names: ["self", "status", "body", "content_type"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self, status, body, content_type) {
        __rt.call(__rt.attr(self, "send_response"), [status], __rt.kw([]));
        __rt.call(__rt.attr(self, "send_header"), ["Content-Type", content_type], __rt.kw([]));
        __rt.call(__rt.attr(self, "send_header"), ["Content-Length", __rt.call(__rt.b["str"], [__rt.call(__rt.b["len"], [body], __rt.kw([]))], __rt.kw([]))], __rt.kw([]));
        __rt.call(__rt.attr(self, "send_header"), ["Cache-Control", "no-store"], __rt.kw([]));
        __rt.call(__rt.attr(self, "send_header"), ["X-Game-Engine", __rt.call(__rt.b["getattr"], [__rt.attr(self, "server"), "engine_mode", "generated"], __rt.kw([]))], __rt.kw([]));
        __rt.call(__rt.attr(self, "end_headers"), [], __rt.kw([]));
        __rt.call(__rt.attr(__rt.attr(self, "wfile"), "write"), [body], __rt.kw([]));
        return null;
    }), "_token": __rt.fn("_token", { names: ["self"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self) {
        let auth;
        auth = __rt.call(__rt.attr(__rt.attr(self, "headers"), "get"), ["Authorization", ""], __rt.kw([]));
        return (__rt.truth(__rt.call(__rt.attr(auth, "startswith"), ["Bearer "], __rt.kw([]))) ? __rt.item(auth, __rt.slice(7, null, null)) : null);
        return null;
    }), "_guard_origin": __rt.fn("_guard_origin", { names: ["self"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self) {
        let origin;
        origin = __rt.call(__rt.attr(__rt.attr(self, "headers"), "get"), ["Origin"], __rt.kw([]));
        if (__rt.truth(__rt.and_(() => origin, () => __rt.compare(["NotEq"], [() => origin, () => __rt.bin("Add", "http://", __rt.call(__rt.attr(__rt.attr(self, "headers"), "get"), ["Host", ""], __rt.kw([])))])))) {
            throw __rt.call(ServiceError, ["ORIGIN_REJECTED", "Cross-origin writes are not enabled.", 403], __rt.kw([]));
        }
        return null;
    }), "_handle": __rt.fn("_handle", { names: ["self", "action"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self, action) {
        try {
            __rt.call(action, [], __rt.kw([]));
        }
        catch (__t1) {
            if (__rt.matches(__t1, ServiceError)) {
                let error = __t1;
                __rt.call(__rt.attr(self, "_json"), [__rt.attr(error, "status"), __rt.dict([["dt", null], ["err", __rt.dict([["cd", __rt.attr(error, "code")], ["msg", __rt.call(__rt.b["str"], [error], __rt.kw([]))]])]])], __rt.kw([]));
            }
            else if (__rt.matches(__t1, __rt.tuple([__rt.b["ValueError"], __rt.b["UnicodeError"], __rt.b["TypeError"], __rt.b["KeyError"]]))) {
                let error = __t1;
                __rt.call(__rt.attr(self, "_json"), [400, __rt.dict([["dt", null], ["err", __rt.dict([["cd", "BAD_REQUEST"], ["msg", __rt.item(__rt.call(__rt.b["str"], [error], __rt.kw([])), __rt.slice(null, 160, null))]])]])], __rt.kw([]));
            }
            else if (__rt.matches(__t1, __rt.tuple([__rt.b["BrokenPipeError"], __rt.b["ConnectionResetError"]]))) { }
            else if (__rt.matches(__t1, __rt.b["Exception"])) {
                __rt.call(__rt.attr(logging, "exception"), ["Request failed"], __rt.kw([]));
                __rt.call(__rt.attr(self, "_json"), [500, __rt.dict([["dt", null], ["err", __rt.dict([["cd", "INTERNAL_ERROR"], ["msg", "Request was not committed."]])]])], __rt.kw([]));
            }
            else {
                throw __t1;
            }
        }
        return null;
    }), "do_GET": __rt.fn("do_GET", { names: ["self"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self) { __rt.call(__rt.attr(self, "_handle"), [__rt.attr(self, "_get")], __rt.kw([])); return null; }), "_get": __rt.fn("_get", { names: ["self"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self) {
        let game_id, limit, path, service;
        path = __rt.attr(__rt.call(urlsplit, [__rt.attr(self, "path")], __rt.kw([])), "path");
        service = __rt.attr(__rt.attr(self, "server"), "service");
        if (__rt.truth(__rt.compare(["Eq"], [() => path, () => "/health"]))) {
            __rt.call(__rt.attr(self, "_json"), [200, __rt.dict([["status", "ok"], ["mode", "generated"], ["api_version", 1], ["service_id", __rt.call(__rt.b["getattr"], [__rt.attr(self, "server"), "service_id", "development"], __rt.kw([]))], ["games", __rt.call(__rt.attr(__rt.attr(service, "registry"), "catalog"), [], __rt.kw([]))], ["currency", "DEMO"]])], __rt.kw([]));
        }
        else {
            if (__rt.truth(__rt.compare(["Eq"], [() => path, () => "/api/v1/games"]))) {
                __rt.call(__rt.attr(self, "_json"), [200, __rt.dict([["games", __rt.call(__rt.attr(__rt.attr(service, "registry"), "catalog"), [], __rt.kw([]))]])], __rt.kw([]));
            }
            else {
                if (__rt.truth(__rt.compare(["Eq"], [() => path, () => "/api/v1/wallet"]))) {
                    __rt.call(__rt.attr(self, "_json"), [200, __rt.call(__rt.attr(service, "wallet"), [__rt.call(__rt.attr(self, "_token"), [], __rt.kw([]))], __rt.kw([]))], __rt.kw([]));
                }
                else {
                    if (__rt.truth(__rt.compare(["Eq"], [() => path, () => "/api/v1/history"]))) {
                        limit = __rt.call(__rt.b["int"], [__rt.item(__rt.call(__rt.attr(__rt.call(parse_qs, [__rt.attr(__rt.call(urlsplit, [__rt.attr(self, "path")], __rt.kw([])), "query")], __rt.kw([])), "get"), ["limit", ["20"]], __rt.kw([])), 0)], __rt.kw([]));
                        __rt.call(__rt.attr(self, "_json"), [200, __rt.dict([["spins", __rt.call(__rt.attr(service, "history"), [__rt.call(__rt.attr(self, "_token"), [], __rt.kw([])), limit], __rt.kw([]))]])], __rt.kw([]));
                    }
                    else {
                        if (__rt.truth(__rt.and_(() => __rt.call(__rt.attr(path, "startswith"), ["/api/v1/games/"], __rt.kw([])), () => __rt.call(__rt.attr(path, "endswith"), ["/state"], __rt.kw([]))))) {
                            game_id = __rt.call(__rt.attr(__rt.call(__rt.attr(path, "removeprefix"), ["/api/v1/games/"], __rt.kw([])), "removesuffix"), ["/state"], __rt.kw([]));
                            __rt.call(__rt.attr(self, "_json"), [200, __rt.call(__rt.attr(service, "state"), [__rt.call(__rt.attr(self, "_token"), [], __rt.kw([])), game_id], __rt.kw([]))], __rt.kw([]));
                        }
                        else {
                            if (__rt.truth(__rt.call(__rt.attr(path, "startswith"), [__rt.tuple(["/api/", "/game-api/", "/web-api/"])], __rt.kw([])))) {
                                throw __rt.call(ServiceError, ["NOT_FOUND", "Unknown API endpoint.", 404], __rt.kw([]));
                            }
                            else {
                                __rt.call(__rt.attr(self, "serve_assets"), [], __rt.kw([]));
                            }
                        }
                    }
                }
            }
        }
        return null;
    }), "do_POST": __rt.fn("do_POST", { names: ["self"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self) { __rt.call(__rt.attr(self, "_handle"), [__rt.attr(self, "_post")], __rt.kw([])); return null; }), "_post": __rt.fn("_post", { names: ["self"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self) {
        let body, game_id, length, path, payload, result, service;
        __rt.call(__rt.attr(self, "_guard_origin"), [], __rt.kw([]));
        length = __rt.call(__rt.b["int"], [__rt.call(__rt.attr(__rt.attr(self, "headers"), "get"), ["Content-Length", "0"], __rt.kw([]))], __rt.kw([]));
        if (__rt.truth(__rt.unary("Not", __rt.compare(["LtE", "LtE"], [() => 0, () => length, () => 16384])))) {
            throw __rt.call(ServiceError, ["BODY_TOO_LARGE", "Request body exceeds 16 KiB.", 413], __rt.kw([]));
        }
        body = __rt.call(__rt.attr(__rt.attr(self, "rfile"), "read"), [length], __rt.kw([]));
        path = __rt.attr(__rt.call(urlsplit, [__rt.attr(self, "path")], __rt.kw([])), "path");
        service = __rt.attr(__rt.attr(self, "server"), "service");
        if (__rt.truth(__rt.call(__rt.attr(path, "startswith"), ["/api/"], __rt.kw([])))) {
            if (__rt.truth(__rt.compare(["NotEq"], [() => __rt.call(__rt.attr(__rt.attr(self, "headers"), "get_content_type"), [], __rt.kw([])), () => "application/json"]))) {
                throw __rt.call(ServiceError, ["CONTENT_TYPE", "Use application/json.", 415], __rt.kw([]));
            }
            payload = __rt.call(__rt.attr(json, "loads"), [__rt.or_(() => body, () => Buffer.from([123, 125]))], __rt.kw([]));
            if (__rt.truth(__rt.unary("Not", __rt.call(__rt.b["isinstance"], [payload, __rt.b["dict"]], __rt.kw([]))))) {
                throw __rt.call(ServiceError, ["BAD_REQUEST", "Expected a JSON object."], __rt.kw([]));
            }
            if (__rt.truth(__rt.compare(["Eq"], [() => path, () => "/api/v1/sessions"]))) {
                __rt.call(__rt.attr(self, "_json"), [201, __rt.call(__rt.attr(service, "create_session"), [], __rt.kw([]))], __rt.kw([]));
            }
            else {
                if (__rt.truth(__rt.and_(() => __rt.call(__rt.attr(path, "startswith"), ["/api/v1/games/"], __rt.kw([])), () => __rt.call(__rt.attr(path, "endswith"), ["/launch"], __rt.kw([]))))) {
                    game_id = __rt.call(__rt.attr(__rt.call(__rt.attr(path, "removeprefix"), ["/api/v1/games/"], __rt.kw([])), "removesuffix"), ["/launch"], __rt.kw([]));
                    __rt.call(__rt.attr(self, "_json"), [201, __rt.call(__rt.attr(self, "launch_game"), [game_id, __rt.call(__rt.attr(payload, "get"), ["language", "zh"], __rt.kw([]))], __rt.kw([]))], __rt.kw([]));
                }
                else {
                    if (__rt.truth(__rt.and_(() => __rt.call(__rt.attr(path, "startswith"), ["/api/v1/games/"], __rt.kw([])), () => __rt.call(__rt.attr(path, "endswith"), ["/spin"], __rt.kw([]))))) {
                        game_id = __rt.call(__rt.attr(__rt.call(__rt.attr(path, "removeprefix"), ["/api/v1/games/"], __rt.kw([])), "removesuffix"), ["/spin"], __rt.kw([]));
                        result = __rt.call(__rt.attr(service, "spin"), [__rt.call(__rt.attr(self, "_token"), [], __rt.kw([])), game_id, __rt.call(__rt.attr(__rt.attr(self, "headers"), "get"), ["Idempotency-Key"], __rt.kw([])), __rt.call(__rt.attr(payload, "get"), ["previous_sid"], __rt.kw([])), __rt.call(__rt.attr(payload, "get"), ["bet", __rt.dict([])], __rt.kw([]))], __rt.kw([]));
                        __rt.call(__rt.attr(self, "_json"), [200, result], __rt.kw([]));
                    }
                    else {
                        throw __rt.call(ServiceError, ["NOT_FOUND", "Unknown API endpoint.", 404], __rt.kw([]));
                    }
                }
            }
            return null;
        }
        __rt.call(__rt.attr(self, "compatibility_post"), [path, body], __rt.kw([]));
        return null;
    }), "launch_game": __rt.fn("launch_game", { names: ["self", "game_id", "language"], kwonly: [], defaults: { "language": "zh" }, vararg: null, kwarg: null }, function (self, game_id, language) { throw __rt.call(ServiceError, ["NOT_FOUND", "This service does not host game clients.", 404], __rt.kw([])); return null; }), "compatibility_post": __rt.fn("compatibility_post", { names: ["self", "path", "body"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self, path, body) { throw __rt.call(ServiceError, ["NOT_FOUND", "Unknown API endpoint.", 404], __rt.kw([])); return null; }), "serve_assets": __rt.fn("serve_assets", { names: ["self"], kwonly: [], defaults: {}, vararg: null, kwarg: null }, function (self) { throw __rt.call(ServiceError, ["NOT_FOUND", "This service exposes JSON API only.", 404], __rt.kw([])); return null; }) });
APIHandler = __rt.cls("APIHandler", [PlatformRoutes, BaseHTTPRequestHandler], {});
