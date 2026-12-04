/* 录制工作台的屏幕外游戏可能收不到 Chromium 的动画帧。仅在自动窗格中用真实经过的时间补交待执行的回调。 */
(function () {
  if (window === window.top || typeof window.requestAnimationFrame !== 'function' || window.__fpRecorderFrameClock) return;
  var nativeRequest = window.requestAnimationFrame, nativeCancel = window.cancelAnimationFrame;
  var pending = new Map(), lastNative = performance.now(), timer = 0;
  function request(callback) {
    if (typeof callback !== 'function') return nativeRequest.call(window,callback);
    var handle = nativeRequest.call(window,function (time) {
      if (!pending.delete(handle)) return;
      lastNative = performance.now();
      callback.call(window,time);
    });
    pending.set(handle,callback);
    return handle;
  }
  function cancel(handle) {
    pending.delete(handle);
    nativeCancel.call(window,handle);
  }
  window.requestAnimationFrame = request;
  window.cancelAnimationFrame = cancel;
  // 有些旧引擎在启动时就缓存前缀版入口。
  if (window.webkitRequestAnimationFrame === nativeRequest) window.webkitRequestAnimationFrame = request;
  if (window.webkitCancelAnimationFrame === nativeCancel) window.webkitCancelAnimationFrame = cancel;
  var panelClocks = new WeakMap(), lastPanelSample = -Infinity;
  function advancePanels(now) {
    if (typeof document.getAnimations !== 'function' || now-lastPanelSample < 250) return;
    lastPanelSample = now;
    document.getAnimations().forEach(function (animation) {
      var effect = animation.effect, target = effect && effect.target;
      if (!target || typeof target.closest !== 'function' || !target.closest('.gh-vrf-popup-anim,#user-profile,#game-overlay,#splash,#npveSplash') ||
          animation.playState !== 'running' || animation.playbackRate !== 1 || !effect.getComputedTiming) {
        panelClocks.delete(animation);
        return;
      }
      var timing = effect.getComputedTiming(), time = animation.currentTime;
      if (time === null && animation.pending) time = 0;
      if (timing.iterations !== 1 || !Number.isFinite(timing.endTime) || typeof time !== 'number' || time >= timing.endTime) return;
      var seen = panelClocks.get(animation);
      if (!seen || seen.time !== time || seen.end !== timing.endTime) {
        panelClocks.set(animation,{time:time,end:timing.endTime,since:now});
      } else if (now-seen.since >= Math.max(250,timing.endTime-time)) {
        // 原版 PG 确认框的 220 毫秒动画在屏幕外可能始终 pending。仅在原时长已过且时间轴确实停住时结束它。
        animation.finish();
        panelClocks.delete(animation);
      }
    });
  }
  function tick() {
    var now = performance.now();
    advancePanels(now);
    if (!pending.size || now-lastNative<250) return;
    Array.from(pending).forEach(function (item) {
      var handle=item[0];
      if (!pending.has(handle)) return; // 同一帧中，前一个回调可以取消后一个。
      cancel(handle);
      try { item[1].call(window,now); } catch (error) {
        setTimeout(function () { throw error; },0);
      }
    });
  }
  function setOffscreen(offscreen) {
    // 屏幕外只需推进游戏的实际时间；可见区域仍由浏览器按屏幕刷新率绘制。
    if (offscreen && !timer) timer=setInterval(tick,1000/12);
    else if (!offscreen && timer) { clearInterval(timer); timer=0; panelClocks=new WeakMap(); }
  }
  Object.defineProperty(window,'__fpRecorderFrameClock',{value:setOffscreen});
  window.addEventListener('pagehide',function () { setOffscreen(false); });
}());
