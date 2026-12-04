// Playwright 的 page.websocket 没有 frame。使用绑定提供的真实 frame 归属游戏文档发出的消息。
(() => {
  if (window === window.top || typeof WebSocket !== 'function') return;
  const Native = WebSocket;
  const send = Native.prototype.send;
  const chains = new WeakMap();
  const pending = new Set();
  const binary = async data => {
    if (data instanceof Blob) data = await data.arrayBuffer();
    const bytes = ArrayBuffer.isView(data)
      ? new Uint8Array(data.buffer, data.byteOffset, data.byteLength) : new Uint8Array(data);
    const pieces = [];
    for (let i = 0; i < bytes.length; i += 16384)
      pieces.push(String.fromCharCode.apply(null, bytes.subarray(i, i + 16384)));
    return btoa(pieces.join(''));
  };
  function observe(socket, direction, data) {
    // 游戏可以在 send 后立即复用缓冲区，按事件发生时复制。Blob 本身不可变。
    if (ArrayBuffer.isView(data)) data = new Uint8Array(data.buffer, data.byteOffset, data.byteLength).slice();
    else if (data instanceof ArrayBuffer) data = data.slice(0);
    else if (typeof data !== 'string' && !(data instanceof Blob)) return;
    const last = chains.get(socket) || Promise.resolve();
    const next = last.then(async () => {
      const text = typeof data === 'string';
      await window.__fpCaptureWire(socket.url, direction, text ? 'text' : 'base64', text ? data : await binary(data));
    }).catch(() => {});
    chains.set(socket, next);
    pending.add(next);
    next.then(() => pending.delete(next));
  }
  Native.prototype.send = function (data) {
    const result = send.apply(this, arguments);
    try { observe(this, 'sent', data); } catch (_) {}
    return result;
  };
  window.WebSocket = new Proxy(Native, {
    construct(target, args, receiver) {
      const socket = Reflect.construct(target, args, receiver);
      socket.addEventListener('message', event => {
        try { observe(socket, 'received', event.data); } catch (_) {}
      });
      return socket;
    }
  });
  Object.defineProperty(window, '__fpCaptureDrainWire', {
    value: () => Promise.all(Array.from(pending)), configurable: true,
  });
})();
