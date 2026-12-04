import { request } from 'node:https';
import { isIP } from 'node:net';
import { Readable } from 'node:stream';

// 签发和出口核对共用同一来源地址。绑定失败时保留错误，避免切回临时地址。
export function createTesTransport(localAddress) {
  if (!localAddress) return fetch;
  const family = isIP(localAddress);
  if (!family) throw new Error('FP_TES_LOCAL_ADDRESS 必须是本机网卡上的单个 IP 地址。');
  return (url, { method = 'GET', headers, signal, body } = {}) => new Promise((resolve, reject) => {
    const req = request(url, { method, headers, signal, family, localAddress }, res => {
      const status = res.statusCode;
      const payload = [204, 205, 304].includes(status) ? null : Readable.toWeb(res);
      if (!payload) res.resume();
      resolve(new Response(payload, { status, headers: res.headers }));
    });
    req.on('error', reject);
    req.end(body);
  });
}
