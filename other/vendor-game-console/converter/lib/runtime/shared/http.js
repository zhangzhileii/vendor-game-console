import { createServer } from "node:http";
import { ServiceError, check, object } from "./core.js";
export async function body(req, max = 16384) {
    let size = 0;
    const chunks = [];
    for await (const chunk of req) {
        size += chunk.length;
        check(size <= max, "BODY_TOO_LARGE", "Request too large", 413);
        chunks.push(chunk);
    }
    return Buffer.concat(chunks);
}
export async function jsonBody(req, max = 16384) {
    check(req.headers["content-type"]?.split(";")[0] === "application/json", "CONTENT_TYPE");
    return object(utf8(await body(req, max)));
}
export function utf8(value) {
    try {
        return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(value);
    }
    catch {
        throw new ServiceError("JSON_INVALID", "Invalid UTF-8", 400);
    }
}
export function send(res, status, value, headers = {}) {
    const data = Buffer.from(typeof value === "string" ? value : JSON.stringify(value));
    res.writeHead(status, {
        "Content-Type": "application/json; charset=utf-8",
        "Content-Length": data.length,
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        ...headers,
    });
    res.end(data);
}
export function success(res, data, status = 200, headers = {}) {
    send(res, status, { data, error: null }, headers);
}
export function server(fn) {
    return createServer((req, res) => {
        fn(req, res).catch((e) => {
            if (res.headersSent) {
                res.destroy();
                return;
            }
            const safe = e instanceof ServiceError
                ? e
                : new ServiceError("SERVICE_UNAVAILABLE", "Request failed; inspect service logs", 503);
            if (!(e instanceof ServiceError))
                console.error(e.stack);
            send(res, safe.status, {
                data: null,
                error: { code: safe.code, message: safe.message },
            });
        });
    });
}
export async function listen(s, port = 0, host = "127.0.0.1") {
    await new Promise((ok, fail) => {
        s.once("error", fail);
        s.listen(port, host, ok);
    });
    return s.address().port;
}
export async function fetchBounded(url, init = {}, max = 65536) {
    const response = await fetch(url, {
        ...init,
        redirect: "manual",
        signal: AbortSignal.timeout(init.timeout ?? 3000),
    });
    const reader = response.body?.getReader();
    let size = 0;
    const chunks = [];
    if (reader)
        try {
            while (true) {
                const { done, value } = await reader.read();
                if (done)
                    break;
                size += value.length;
                if (size > max)
                    throw new Error("Response too large");
                chunks.push(Buffer.from(value));
            }
        }
        finally {
            await reader.cancel();
        }
    return {
        status: response.status,
        headers: response.headers,
        body: Buffer.concat(chunks).toString("utf8"),
    };
}
