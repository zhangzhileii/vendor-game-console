// PP 的原版加载器按本窗浏览器类型选择 desktop 或 mobile 资源目录。
(function () {
  if (window === window.top || !/^fp-pp-mobile-[a-f0-9]{32}$/.test(window.name) ||
      !/^\/pp\/v[0-9]+\/[a-z0-9_-]+\/gs2c\/html5Game\.do$/i.test(location.pathname)) return;
  var version = /Chrome\/([0-9.]+)/.exec(navigator.userAgent);
  if (!version || /Android|iPhone|iPad/i.test(navigator.userAgent)) return;
  var agent = 'Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/' +
    version[1] + ' Mobile Safari/537.36';
  Object.defineProperty(navigator, 'userAgent', {configurable:true, get:function () { return agent; }});
}());
