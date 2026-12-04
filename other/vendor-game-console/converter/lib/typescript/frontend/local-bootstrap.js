/* 将原版启动器的已抓取资源和已实现协议接到当前游戏入口。 */
(function () {
  'use strict';
  var aliases = __IMAGE_MAP__;
  var assetPaths = __ASSET_PATHS__;
  var sources = __SOURCE_ROUTES__;
  var apiPaths = __API_PATHS__;
  var launch = new URL(location.href);
  var merchant = window.__GTT_MERCHANT__;
  var token = merchant ? merchant.token : launch.searchParams.get('ops');
  launch.searchParams.set('l', launch.searchParams.get('l') || 'en');
  launch.searchParams.set('btt', merchant ? '1' : '2');
  launch.searchParams.set('ot', merchant ? merchant.operator : 'local-demo');
  if (token) {
    launch.searchParams.set('ops', token);
    // PG 的试玩启动器从 t 读取首次 verifySession 的 tk。
    if (!merchant) launch.searchParams.set('t', token);
  }
  if (merchant) launch.searchParams.delete('mock');
  var domain = '00' + launch.host.replace(/\./g, '=');
  // 原启动器校验 API 域名的编码格式；实际请求在下面按接口名转回当前来源。
  launch.searchParams.set('ao', __API_DOMAIN__);
  launch.searchParams.set('or', domain);
  history.replaceState(history.state, '', launch.href);
  function contains(paths, path) { return Object.prototype.hasOwnProperty.call(paths, path); }
  function urlOf(input) { try { return new URL(input, location.href); } catch (_) { return null; } }
  function localURL(input, image) {
    if (typeof input !== 'string' || !input || input.charAt(0)==='#' || /^(?:blob|data):/i.test(input)) return input;
    var url = urlOf(input);
    if (!url || !/^https?:$/.test(url.protocol)) return input;
    if (contains(apiPaths, url.pathname)) return location.origin + url.pathname + url.search;
    var path;
    try { path = decodeURIComponent(url.pathname); } catch (_) { return url.origin === location.origin ? input : '/__missing_capture__/invalid-path'; }
    var source = url.origin + path;
    if (url.origin === location.origin && contains(assetPaths, path)) {
      return location.origin + (aliases[path] || url.pathname) + url.search + url.hash;
    }
    if (contains(sources, source)) return location.origin + sources[source] + url.hash;
    if (url.origin !== location.origin) {
      // 未登记的动态接口和静态资源都只进入本地缺件路径，去掉外部查询参数。
      return location.origin + '/__missing_capture__/' + url.host + url.pathname;
    }
    return input;
  }
  function isAPI(input) {
    var url = urlOf(input);
    return url && url.origin === location.origin && contains(apiPaths, url.pathname);
  }
  function cssURLs(value) {
    return String(value).replace(/url\(\s*(?:"([^"]*)"|'([^']*)'|([^'"\s()]+))\s*\)/gi, function (all, a, b, c) {
      var input = a || b || c || '';
      if (!/^(?:https?:|\/)/i.test(input)) return all;
      var target = localURL(input, true);
      return target === input ? all : 'url("' + target.replace(/"/g, '%22') + '")';
    });
  }
  function srcset(value) {
    // data URL 可以含逗号，按 srcset 的候选起始位置替换网络地址。
    return String(value).replace(/(^|,\s*|\s+)(data:[^\s]+|[^,\s]+)/gi, function (_, prefix, url) {
      return prefix + (/^[\d.]+[wx]$/i.test(url) ? url : localURL(url, true));
    });
  }
  function sourceAttribute(key, value) {
    if (/^(?:srcset|imagesrcset)$/i.test(key)) return srcset(value);
    if (/^style$/i.test(key)) return cssURLs(value);
    return localURL(String(value), this.tagName === 'IMG' || this.tagName === 'SOURCE');
  }
  // 外部统计脚本不参与游戏。离线版不创建其请求，也不伪造加载成功。
  function externalAnalytics(node,key,value) {
    if (node.tagName !== 'SCRIPT' || String(key).toLowerCase() !== 'src') return false;
    var url=urlOf(value);
    return !!url && url.origin !== location.origin && url.hostname === 'www.googletagmanager.com' && url.pathname === '/gtm.js';
  }
  function property(type, key, rewrite) {
    if (!type) return;
    var descriptor = Object.getOwnPropertyDescriptor(type.prototype, key);
    if (!descriptor || !descriptor.configurable || !descriptor.set) return;
    Object.defineProperty(type.prototype, key, {
      configurable: true, enumerable: descriptor.enumerable, get: descriptor.get,
      set: function (value) { if (externalAnalytics(this,key,value)) return; descriptor.set.call(this, rewrite ? rewrite(value) : sourceAttribute.call(this, key, value)); }
    });
  }
  property(window.HTMLImageElement, 'src'); property(window.HTMLScriptElement, 'src');
  property(window.HTMLLinkElement, 'href'); property(window.HTMLSourceElement, 'src');
  property(window.HTMLMediaElement, 'src');
  property(window.HTMLImageElement, 'srcset', srcset); property(window.HTMLSourceElement, 'srcset', srcset);
  property(window.CSSStyleDeclaration, 'background', cssURLs);
  property(window.CSSStyleDeclaration, 'backgroundImage', cssURLs);
  property(window.CSSStyleDeclaration, 'cssText', cssURLs);
  var styleProto = window.HTMLStyleElement && HTMLStyleElement.prototype;
  function patchStyleText(key, proto) {
    var d = Object.getOwnPropertyDescriptor(proto, key);
    if (styleProto && d && d.get && d.set) Object.defineProperty(styleProto, key, {
      configurable: true, get: d.get, set: function (value) { d.set.call(this, cssURLs(value)); }
    });
  }
  patchStyleText('textContent', Node.prototype);
  patchStyleText('innerHTML', Element.prototype);
  if (styleProto) {
    ['appendChild', 'insertBefore'].forEach(function (key) {
      var append = styleProto[key];
      styleProto[key] = function (node) {
        if (node && node.nodeType === 3) node.data = cssURLs(node.data);
        return append.apply(this, arguments);
      };
    });
  }
  if (window.CSSStyleSheet && CSSStyleSheet.prototype.insertRule) {
    var insert = CSSStyleSheet.prototype.insertRule;
    CSSStyleSheet.prototype.insertRule = function (rule) {
      var args = Array.prototype.slice.call(arguments);
      args[0] = cssURLs(rule);
      return insert.apply(this, args);
    };
  }
  if (window.CSSStyleDeclaration) {
    var setStyle = CSSStyleDeclaration.prototype.setProperty;
    CSSStyleDeclaration.prototype.setProperty = function (name, value, priority) {
      return setStyle.call(this, name, typeof value === 'string' && /url\(/i.test(value) ? cssURLs(value) : value, priority);
    };
  }
  var set = Element.prototype.setAttribute;
  Element.prototype.setAttribute = function (key, value) {
    if (externalAnalytics(this,key,value)) return;
    if (/^(src|href|srcset|imagesrcset|style)$/i.test(key)) value = sourceAttribute.call(this, key, value);
    return set.call(this, key, value);
  };
  // HTML 片段解析不会调用 img.src 的 setter。在惰性模板里处理后再交回原版菜单。
  var inner = Object.getOwnPropertyDescriptor(Element.prototype, 'innerHTML');
  function localMarkup(html) {
    if (typeof html !== 'string' || !/<(?:img|source|style|link)\b|\sstyle\s*=/i.test(html)) return html;
    var tpl = document.createElement('template');
    if (!tpl.content) return html;
    inner.set.call(tpl, html);
    var elements = tpl.content.querySelectorAll('img,source,style,[style],link[as="image"]'), changed = false;
    for (var i=0; i<elements.length; i++) {
      var el = elements[i];
      if (el.tagName === 'STYLE') {
        var css = cssURLs(el.textContent);
        if (css !== el.textContent) { el.textContent = css; changed = true; }
      }
      ['src','srcset','href','imagesrcset','style'].forEach(function (key) {
        var value = el.getAttribute(key);
        if (value === null || (key==='href' && el.tagName!=='LINK')) return;
        var local = sourceAttribute.call(el,key,value);
        if (local !== value) { set.call(el,key,local); changed=true; }
      });
    }
    return changed ? inner.get.call(tpl) : html;
  }
  if (inner && inner.configurable && inner.get && inner.set) {
    Object.defineProperty(Element.prototype, 'innerHTML', {
      configurable:true, enumerable:inner.enumerable, get:inner.get,
      set:function (value) { inner.set.call(this, localMarkup(value)); }
    });
    var insertHTML = Element.prototype.insertAdjacentHTML;
    if (insertHTML) Element.prototype.insertAdjacentHTML = function (pos, html) {
      return insertHTML.call(this,pos,localMarkup(html));
    };
  }
  function notify(path, ok) {
    if (parent !== window && /\/GameInfo\/Get$/.test(path)) parent.postMessage({type: ok ? 'demo:ready' : 'demo:error'}, location.origin);
  }
  var open = XMLHttpRequest.prototype.open, send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, input) {
    var args = Array.prototype.slice.call(arguments);
    args[1] = localURL(String(input));
    this.__localGameAPI = isAPI(args[1]) ? urlOf(args[1]).pathname : '';
    return open.apply(this, args);
  };
  XMLHttpRequest.prototype.send = function (body) {
    if (this.__localGameAPI && token) {
      this.setRequestHeader('X-Local-Game-Session', token);
      this.addEventListener('load', function () { notify(this.__localGameAPI, this.status === 200); }, {once: true});
    }
    return send.call(this, body);
  };
  if (window.fetch) {
    var fetch = window.fetch;
    window.fetch = function (input, init) {
      var hasRequest = typeof Request === 'function' && input instanceof Request;
      var original = hasRequest ? input.url : String(input), target = localURL(original);
      var request = hasRequest && target !== original ? new Request(target, input) : hasRequest ? input : target;
      if (!token || !isAPI(target)) return fetch.call(this, request, init);
      var opts = Object.assign({}, init || {});
      opts.headers = new Headers(opts.headers || (hasRequest ? input.headers : undefined));
      opts.headers.set('X-Local-Game-Session', token);
      return fetch.call(this, request, opts).then(function (result) { notify(urlOf(target).pathname, result.ok); return result; });
    };
  }
})();
