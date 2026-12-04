import * as p from "../compat/runtime.js";
import { BytesIO } from "../compat/platform.js";
import { ServiceError } from "../shared/core.js";
export function method(object, name, ...args) {
    return p.call(p.attr(object, name), args);
}
export function handlerFor(app, req, bytes) {
    class Headers extends p.Dict {
        has(k) {
            return super.has(String(k).toLowerCase());
        }
        get(k) {
            return super.get(String(k).toLowerCase());
        }
        set(k, v) {
            return super.set(String(k).toLowerCase(), v);
        }
        get_content_type = () => String(req.headers["content-type"] ?? "text/plain").split(";")[0];
    }
    const headers = new Headers(Object.entries(req.headers).map(([k, v]) => [
        k,
        Array.isArray(v) ? v.join(", ") : String(v),
    ]));
    const chunks = [], context = {
        server: app,
        path: req.url,
        command: req.method,
        headers,
        directory: p.sourcePath("clients"),
        rfile: new BytesIO(bytes),
        wfile: {
            write: (v) => {
                chunks.push(Buffer.from(v));
            },
            flush: () => null,
        },
        __status: 200,
        __headers: {},
        __chunks: chunks,
        __remote: req.socket.remoteAddress,
        __websocket: () => {
            throw new ServiceError("INVALID_REQUEST", "WebSocket upgrade required");
        },
    };
    return p.call(app.handler, [context]);
}
export function dispatch(app, req, res, bytes) {
    const handler = handlerFor(app, req, bytes);
    method(handler, req.method === "GET"
        ? "do_GET"
        : req.method === "HEAD"
            ? "do_HEAD"
            : req.method === "POST"
                ? "do_POST"
                : "unsupported_method");
    const payload = Buffer.concat(handler.__chunks);
    res.writeHead(handler.__status, {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Length": payload.length,
        ...handler.__headers,
    });
    res.end(req.method === "HEAD" ? undefined : payload);
}
