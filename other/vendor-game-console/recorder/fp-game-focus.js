// 游戏文档在加载、重连和菜单动画后可能主动聚焦画布，从而把工作台滚到屏幕外的窗格。
(function () {
  if (window === window.top) return;
  function keyboardOnly(original) {
    return function () {
      var e = window.event;
      if (e && e.isTrusted && (e.type === 'keydown' || e.type === 'keyup')) {
        return original.call(this, {preventScroll:true});
      }
    };
  }
  HTMLElement.prototype.focus = keyboardOnly(HTMLElement.prototype.focus);
  window.focus = function () {};
  function clearAutoFocus(root) {
    if (root.nodeType !== 1) return;
    root.removeAttribute('autofocus');
    if (root.firstElementChild) {
      var fields = root.querySelectorAll('[autofocus]');
      for (var i=0; i<fields.length; i++) fields[i].removeAttribute('autofocus');
    }
  }
  new MutationObserver(function (changes) {
    changes.forEach(function (change) {
      if (change.type === 'attributes') change.target.removeAttribute('autofocus');
      else change.addedNodes.forEach(clearAutoFocus);
    });
  }).observe(document, {subtree:true, childList:true, attributes:true, attributeFilter:['autofocus']});
})();
