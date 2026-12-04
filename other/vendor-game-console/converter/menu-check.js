// 只在隔离验收浏览器安装。记录原版脚本给图集着色时实际使用的原图。
(function () {
  const drawn = new WeakMap(), encoded = new Map(), fingerprints = new Map(), denied = [];
  document.addEventListener('securitypolicyviolation', e => {
    if (/^(img|connect|style|font)-src/.test(e.effectiveDirective)) denied.push(e.blockedURI.split('?')[0]);
  });
  const draw = CanvasRenderingContext2D.prototype.drawImage;
  CanvasRenderingContext2D.prototype.drawImage = function (image) {
    const result = draw.apply(this, arguments);
    const sources = image instanceof HTMLCanvasElement ? drawn.get(image) : [image.currentSrc || image.src];
    if (sources) {
      const set = drawn.get(this.canvas) || new Set();
      for (const source of sources) if (source && set.size < 16) set.add(source);
      drawn.set(this.canvas, set);
    }
    return result;
  };
  const encode = HTMLCanvasElement.prototype.toDataURL;
  HTMLCanvasElement.prototype.toDataURL = function () {
    const value = encode.apply(this, arguments), sources = drawn.get(this);
    if (sources && encoded.size < 256) encoded.set(value, Array.from(sources));
    return value;
  };
  // 原版会在图片解码后释放临时 Blob 地址；在释放前读取已存在的 Blob，不重新联网。
  const blobs = new Map(), create = URL.createObjectURL;
  let blobBytes = 0;
  URL.createObjectURL = function (blob) {
    const value = create.apply(this, arguments);
    if (blob instanceof Blob && blob.size <= 16 * 1024 * 1024 && blobBytes + blob.size <= 128 * 1024 * 1024 && blobs.size < 2048) {
      blobs.set(value, blob);
      blobBytes += blob.size;
    }
    return value;
  };
  function identify(url) {
    if (!fingerprints.has(url)) fingerprints.set(url, (async () => {
      const u = new URL(url, location.href);
      const path = u.protocol === 'blob:' || u.protocol === 'data:' ? u.protocol : u.pathname;
      try {
        let bytes;
        if (u.protocol === 'data:') {
          const pos = url.indexOf(',');
          if (pos < 0 || url.length > 24 * 1024 * 1024) throw Error();
          const raw = /;base64,/i.test(url.slice(0, pos+1)) ? atob(url.slice(pos+1)) : decodeURIComponent(url.slice(pos+1));
          bytes = Uint8Array.from(raw, c => c.charCodeAt(0));
        } else if (blobs.has(url)) {
          bytes = new Uint8Array(await blobs.get(url).arrayBuffer());
        } else {
          if (u.origin !== location.origin) return {path: u.origin+u.pathname, error:'外部图片引用'};
          const response = await fetch(url);
          if (!response.ok) return {path, error:'HTTP '+response.status};
          bytes = new Uint8Array(await response.arrayBuffer());
        }
        const sha = await crypto.subtle.digest('SHA-256',bytes);
        return {path, sha256:Array.from(new Uint8Array(sha), n=>n.toString(16).padStart(2,'0')).join('')};
      } catch (_) { return {path, error:'未取得图集正文'}; }
    })());
    return fingerprints.get(url);
  }
  async function inspect(root) {
    const urls = new Set(), missing = [], tags = new Set();
    function collect() { for (const el of [root, ...root.querySelectorAll('*')]) {
      if (!el.getClientRects().length || getComputedStyle(el).visibility === 'hidden') continue;
      if (el.tagName === 'IMG') {
        const src = el.currentSrc || el.src;
        if (src) {
          urls.add(src);
          tags.add(el);
        }
      }
      for (const pseudo of [null, '::before', '::after']) {
        const style = getComputedStyle(el,pseudo);
        if (pseudo && (style.content === 'none' || style.content === 'normal')) continue;
        for (const property of [style.backgroundImage,style.maskImage,style.webkitMaskImage,style.content]) {
          if (property && property.includes('url('))
            for (const m of property.matchAll(/url\(["']?([^"')]+)["']?\)/g)) urls.add(m[1]);
        }
      }
    } }
    collect();
    // 原版会在规则或赔付表滚动时加载后半页。逐屏触发，保留各屏实际出现的图集。
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    const scrolls = [root, ...root.querySelectorAll('*')].filter(el => el.clientHeight > 30 &&
      el.scrollHeight > el.clientHeight+2 && /^(auto|scroll|overlay)$/.test(getComputedStyle(el).overflowY));
    let pages = 1, covered = true;
    for (const el of scrolls) {
      const initial = el.scrollTop;
      while (el.scrollTop + el.clientHeight + 2 < el.scrollHeight) {
        if (pages >= 64) { covered = false; break; }
        const before = el.scrollTop;
        el.scrollTop += Math.max(30, Math.floor(el.clientHeight*.85));
        await wait(100);
        collect();
        pages++;
        if (el.scrollTop <= before+1) { covered = false; break; }
      }
      el.scrollTop = initial;
    }
    await wait(200);
    collect();
    for (const img of tags) if (img.isConnected && (!img.complete || !img.naturalWidth)) {
      const u = new URL(img.currentSrc || img.src,location.href);
      missing.push('图片未解码 '+ (/^https?:$/.test(u.protocol) ? u.pathname : u.protocol));
    }
    const images = [];
    for (const url of urls) {
      const result = await identify(url);
      if (encoded.has(url)) result.sources = await Promise.all(encoded.get(url).map(identify));
      images.push(result);
    }
    return {images, missing, denied, pages, covered};
  }
  window.__fpMenuCheck = {inspect, denied};
})();
