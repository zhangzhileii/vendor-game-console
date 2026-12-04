(function () {
  'use strict';
  var current=null;
  function close() {
    if (!current) return;
    current.setAttribute('aria-expanded','false'); current=null;
  }
  function show(button) {
    close(); current=button;
    button.setAttribute('aria-expanded','true');
    var tip=button.nextElementSibling, rect=button.getBoundingClientRect();
    var left=Math.max(8,Math.min(rect.left,document.documentElement.clientWidth-tip.offsetWidth-8));
    tip.style.left=left+'px';
    tip.style.top=(rect.bottom+tip.offsetHeight+6>window.innerHeight ?
      Math.max(4,rect.top-tip.offsetHeight-4) : rect.bottom+3)+'px';
  }
  Array.prototype.forEach.call(document.querySelectorAll('.help-trigger'),function (button) {
    var wrap=button.parentNode;
    wrap.addEventListener('mouseenter',function () { show(button); });
    wrap.addEventListener('mouseleave',function () { if (current===button && document.activeElement!==button) close(); });
    button.addEventListener('focus',function () { show(button); });
    button.addEventListener('blur',close);
    button.addEventListener('click',function () { show(button); });
  });
  document.addEventListener('click',function (event) {
    if (current && !current.parentNode.contains(event.target)) close();
  });
  document.addEventListener('keydown',function (event) { if (event.key==='Escape') close(); });
  window.addEventListener('scroll',close,true); window.addEventListener('resize',close);
})();
