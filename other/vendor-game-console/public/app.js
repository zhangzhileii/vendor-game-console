(function () {
  'use strict';

  var storageKey = 'vendor-game-workspace.v1';
  var tabKey = 'vendor-game-workspace.tab.v1';
  var retryLimit = 5;
  var readyTimeout = 30000;
  var stablePeriod = 60000;
  var heartbeatPeriod = 20000;
  var windows = new Map();
  var waitingLoads = new Map();
  var loadingWindows = new Set();
  var catalog = new Map();
  var closeQueue = new Set();
  var closing = new Map();
  var closeAttempts = new Map();
  var launchChecks = {
    api_whitelist: '厂商报告 API 白名单校验失败。请核对测试商户的 API 白名单和工作台对外请求的公网出口 IP。',
    source_ip: '请核对工作台请求 FP 时的公网出口 IP 和该测试商户的 IP 白名单。',
    callback: '请核对该测试商户登记的回调地址和回调响应。',
    balance: '请核对厂商返回的余额或可用额度限制。',
    merchant_balance: '厂商报告商户余额或可用额度不足。请核对该测试商户的余额和可用额度。',
    player_session: '请核对该测试玩家的会话校验结果。',
    credentials: '请核对该测试商户的接入凭据。'
  };
  var maxWindows = 0;
  var loadConcurrency = 0;
  var serial = 0;
  var catalogBusy = false;
  var started = false;
  var layout = 'auto';
  var windowFrameHeight = 0;
  var gameSelect = document.getElementById('game');
  var brandSelect = document.getElementById('brand');
  var gameSearch = document.getElementById('game-search');
  var grid = document.getElementById('windows');
  // 观察固定窗位而非 iframe 自身，避免切换显示位置后反复触发观察。
  var slotObserver = typeof IntersectionObserver === 'function' ? new IntersectionObserver(function (entries) {
    entries.forEach(function (entry) {
      var frame = entry.target.querySelector('iframe');
      var card = entry.target.closest('article.recording-slot');
      if (frame && card && Number(card.dataset.spinTarget)>0)
        frame.classList.toggle('offscreen-recording', !entry.isIntersecting);
    });
  }) : null;

  function syncRecordingSlot(item) {
    if (!item.frame || !item.automatic || !managedCapture(item)) return;
    var box = item.slot.getBoundingClientRect();
    item.frame.classList.toggle('offscreen-recording',box.bottom <= 0 || box.right <= 0 ||
      box.top >= window.innerHeight || box.left >= window.innerWidth);
  }
  if (!slotObserver) {
    var syncRecordingSlots = function () { windows.forEach(syncRecordingSlot); };
    document.addEventListener('scroll',syncRecordingSlots,true);
    window.addEventListener('resize',syncRecordingSlots);
  }
  var notice = document.getElementById('notice');
  var reloadCatalog = document.getElementById('reload-catalog');
  var captureBrowser = document.getElementById('capture-browser');
  var tabId;
  var restored;
  var planner, captureCommands, vendorStatus;
  var windowRefresh;

  function refreshWindowList() {
    if (!planner || !started || !managedPage()) return;
    clearTimeout(windowRefresh);
    windowRefresh = setTimeout(function () { planner.refresh(); }, 0);
  }

  function readStorage() {
    try { return JSON.parse(sessionStorage.getItem(storageKey)) || {}; }
    catch (_) { return {}; }
  }

  function save() {
    var items = [];
    windows.forEach(function (item) {
      if (item.captureSaved || closeQueue.has(item.id)) return;
      items.push({id: item.id, gameId: item.game.id, acknowledged: item.acknowledged,
        operationId: item.operationId, renewOperationId: item.renewOperationId, launchFailure: item.launchFailure,
        nextOperation: item.nextOperation, attempts: item.attempts, retryAt: item.retryAt,
        stopped: item.stopped, replacedOnce: item.replacedOnce, openingSize: item.openingSize, spinTarget:item.spinTarget,
        automatic:item.automatic, lastCaptureBatch:item.lastCaptureBatch,rewardSession:item.node.dataset.rewardSession,
        lastRecovery:item.lastRecovery,ppMobile:item.ppMobile});
    });
    try {
      var value = JSON.stringify({windows: items, closed: Array.from(closeQueue), layout: layout});
      sessionStorage.setItem(storageKey, value);
      return true;
    }
    catch (_) { /* 禁用浏览器存储时，当前页面仍可操作。 */ }
  }

  // 临时连接失败后仍可沿原窗恢复。过期、启动被拒和已保存的窗口不能这样重开。
  function resumableStop(item) {
    return item && managedCapture(item) && item.acknowledged && item.spinTarget > 0 &&
      isId(item.lastCaptureBatch) && !item.launchFailure && !item.captureSaved && !item.closingCapture &&
      !item.replacing && !item.finishingFailure && !item.awaitingCatalog && !item.captureStopped &&
      (item.stopped === 'failed' || item.stopped === 'exhausted');
  }

  function resumeStopped(item) {
    item.stopped = null;
    item.nextOperation = 'resume';
    item.retryAt = 0;
    connect(item);
  }

  // 值守只能恢复已绑定的原窗。总页刷新还要核对整份清单并确认断点已存好。
  function canRefreshCapture(cmd) {
    if (!started || !managedPage() || !online() || !cmd || !Array.isArray(cmd.windows) || !cmd.windows.length) return false;
    var whole = cmd.scope === 'workspace';
    if (whole ? (cmd.windows.length !== windows.size || closeQueue.size) :
        (cmd.scope !== 'window' || cmd.windows.length !== 1)) return false;
    var seen = new Set();
    for (var i = 0; i < cmd.windows.length; i++) {
      var ref = cmd.windows[i], item = windows.get(ref.id);
      if (!seen.has(ref.id) && resumableStop(item) && item.phase === 'failed' &&
          item.lastCaptureBatch === ref.batch &&
          (!item.node.dataset.captureBatch || item.node.dataset.captureBatch === ref.batch)) {
        seen.add(ref.id);
        continue;
      }
      if (seen.has(ref.id) || !item || !managedCapture(item) || !item.acknowledged || item.stopped ||
          item.launchFailure || item.closingCapture || item.captureSaved || item.replacing || item.finishingFailure ||
          !isId(ref.batch) || item.node.dataset.captureBatch !== ref.batch || item.lastCaptureBatch !== ref.batch ||
          ['loading','waiting','unconfirmed','ready'].indexOf(item.phase) < 0) return false;
      seen.add(ref.id);
    }
    return true;
  }
  var savingForRestart = false;
  function saveForRestart(refs) {
    if (!started || !managedPage() || !online() || closeQueue.size || !Array.isArray(refs) ||
        !refs.length || refs.length !== windows.size) return false;
    var selected = new Set();
    for (var i = 0; i < refs.length; i++) {
      var ref = refs[i], item = ref && windows.get(ref.id);
      if (!item || selected.has(item) || !managedCapture(item) || item.closingCapture || item.replacing ||
          item.captureSaved || !isId(ref.batch) || item.lastCaptureBatch !== ref.batch ||
          (item.node.dataset.captureBatch && item.node.dataset.captureBatch !== ref.batch)) return false;
      selected.add(item);
    }
    if (!save()) return false;
    savingForRestart = true;
    reflectControls();
    notice.textContent = '正在保存本批录制，暂停自动开窗。更新后按原任务续抓。';
    selected.forEach(closeWindow);
    return true;
  }
  window.__fpRefreshCapture = function (cmd) {
    if (cmd && cmd.scope === 'save-workspace') return saveForRestart(cmd.windows);
    if (!canRefreshCapture(cmd) || !save()) return false;
    if (cmd.scope === 'workspace') {
      setTimeout(function () {
        if (canRefreshCapture(cmd) && save()) window.location.reload();
      }, 0);
    } else {
      var item = windows.get(cmd.windows[0].id);
      if (resumableStop(item)) resumeStopped(item);
      else retry(item,'值守正在恢复原窗，保留本局钱包和录制','resume',Date.now());
    }
    return true;
  };

  // 旧录制器也能通过页面恢复已入场后停住的窗。按本窗的回包进度计时，
  // 单纯重入、换导航或刷新总页均不能重置同一付费局的重试次数。
  function recoverFailedEntries(book) {
    if (!managedPage() || !book.watchdog || !book.watchdog.maxRetries) return;
    var delay = Math.max(15, Number(book.watchdog.entrySeconds) || 90) * 1000;
    var candidates = new Set((book.queue.active || []).filter(function (task) {
      var p = task.conditions && task.conditions.protocol;
      return !p || !p.checks || !p.checks.gameInfo;
    }).map(function (task) { return task.gameId; }));
    windows.forEach(function (item) {
      var batch = item.lastCaptureBatch, cmd = {scope:'window',windows:[{id:item.id,batch:batch}]};
      if (item.stopped || item.refreshReading || !item.spinTarget || !candidates.has(item.game.id) || !canRefreshCapture(cmd)) return;
      var revision = item.revision, endpoint = '/api/windows/' + item.id + '/spin';
      item.refreshReading = true;
      request(endpoint,'POST',{action:'read',batch:batch}).then(function (run) {
        if (!current(item,revision) || !canRefreshCapture(cmd)) return;
        var p = run.conditions && run.conditions.activeProtocol;
        if (!run.entered || run.phase !== 'failed' || run.reason !== 'reload_entry' || run.pendingAttempt ||
            !p || p.checking || p.launchGatewayRow || run.confirmed >= run.target) {
          item.refreshObservation = null;
          return;
        }
        var key = 'fp.return.' + item.id + '.' + batch;
        var progress = [run.confirmed,p.lastSpinRow,p.lastResponseSha256,p.rewardActivity,p.rewardStepSha256].join('/');
        var now = Date.now(), previous = item.refreshObservation;
        if (!previous || previous.progress !== progress) {
          item.refreshObservation = {progress:progress,at:now};
          return;
        }
        if (now - previous.at < delay) return;
        var saved = JSON.parse(sessionStorage.getItem(key) || '{}');
        var tries = saved.confirmed === run.confirmed ? saved.tries || 0 : 0;
        if (tries >= book.watchdog.maxRetries) return;
        sessionStorage.setItem(key,JSON.stringify({confirmed:run.confirmed,tries:tries+1}));
        item.refreshObservation = null;
        window.__fpRefreshCapture(cmd);
      }).catch(function () {
        item.refreshObservation = null;
      }).then(function () { item.refreshReading = false; });
    });
  }

  function randomId() {
    var bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    return Array.prototype.map.call(bytes, function (byte) { return ('0' + byte.toString(16)).slice(-2); }).join('');
  }

  function isId(value) { return typeof value === 'string' && /^[a-f0-9]{32}$/.test(value); }

  function initTab() {
    var saved;
    try { saved = sessionStorage.getItem(tabKey); } catch (_) {}
    var copied = false;
    try { copied = isId(saved) && window.opener && window.opener.sessionStorage.getItem(tabKey) === saved; } catch (_) {}
    var candidate = !copied && isId(saved) ? saved : randomId();

    function start(id, resetCopy) {
      tabId = id;
      document.documentElement.dataset.workspaceTab = id;
      try {
        if (resetCopy) sessionStorage.removeItem(storageKey);
        sessionStorage.setItem(tabKey, id);
      } catch (_) {}
      restored = resetCopy ? {} : readStorage();
      setLayout(restored.layout);
      reflectControls();
      loadCatalog();
    }

    // 浏览器复制标签页时可能连同 sessionStorage 一起复制。活跃页持有编号锁，刷新时释放。
    if (navigator.locks && typeof navigator.locks.request === 'function') {
      function claim(id, resetCopy) {
        navigator.locks.request('vendor-game-workspace.' + id, {ifAvailable: true}, function (lock) {
          if (!lock) { claim(randomId(), true); return; }
          start(id, resetCopy);
          return new Promise(function (release) { window.addEventListener('pagehide', release, {once: true}); });
        }).catch(function () { if (!tabId) start(id, resetCopy); });
      }
      claim(candidate, copied);
    } else {
      start(candidate, copied);
    }
  }

  function online() { return navigator.onLine !== false; }
  function element(tag, className, label) {
    var node = document.createElement(tag);
    node.className = className;
    if (label) node.textContent = label;
    return node;
  }
  function button(className, label, action) {
    var node = element('button', className, label);
    node.type = 'button';
    node.addEventListener('click', action);
    return node;
  }

  function failure(message, retryable, status) {
    var error = new Error(message);
    error.retryable = retryable;
    error.status = status;
    return error;
  }

  function request(path, method, body) {
    var options = {method: method, credentials: 'same-origin', cache: 'no-store', headers: {'X-Workspace-Tab': tabId}};
    if (method === 'DELETE') options.keepalive = true;
    if (body) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    var controller = window.AbortController ? new AbortController() : null;
    if (controller) options.signal = controller.signal;
    return new Promise(function (resolve, reject) {
      var timer = setTimeout(function () {
        if (controller) controller.abort();
        reject(failure('连接请求超时', true));
      }, path === '/api/capture/open' ? 65000 : 18000);
      fetch(path, options).then(function (response) {
        if (response.status === 204) return {};
        if (method === 'DELETE' && (response.ok || response.status === 404 || response.status === 410)) return {};
        return response.json().catch(function () { return {}; }).then(function (data) {
          data = data || {};
          if (!response.ok) {
            var retryable = typeof data.retryable === 'boolean' ? data.retryable : response.status >= 500 || response.status === 429;
            var error = failure(data.message || ('请求失败（HTTP ' + response.status + '）'), retryable, response.status);
            error.code = data.code;
            error.category = data.category;
            error.vendorCode = data.vendorCode;
            throw error;
          }
          return data;
        });
      }).then(function (value) { clearTimeout(timer); resolve(value); }, function (error) {
        clearTimeout(timer);
        reject(error.retryable === undefined ? failure('暂时无法连接工作台服务', true) : error);
      });
    });
  }

  function reflectControls() {
    var remaining = Math.max(0, maxWindows - windows.size);
    brandSelect.disabled = !catalog.size;
    gameSearch.disabled = !catalog.size;
    gameSelect.disabled = !catalog.has(gameSelect.value);
    captureBrowser.disabled = !planner || !planner.hasArchive(gameSelect.value);
    var chosen = catalog.get(gameSelect.value);
    var check = document.getElementById('open-check');
    check.hidden = !chosen || !isCheck(chosen);
    check.disabled = check.hidden || !started || !online() || remaining < 1;
    if (planner) planner.controls();
    document.getElementById('window-count').textContent = windows.size + ' / ' + (maxWindows || '—');
    document.getElementById('empty').hidden = windows.size > 0;
  }

  function setLayout(value) {
    layout = value === 'single' ? 'single' : 'auto';
    grid.className = 'windows' + (layout === 'single' ? ' single' : '');
    document.getElementById('layout-auto').setAttribute('aria-pressed', String(layout === 'auto'));
    document.getElementById('layout-single').setAttribute('aria-pressed', String(layout === 'single'));
    if (started) save();
  }

  function validAspect(ratio) {
    return Number.isFinite(ratio) && ratio >= 0.25 && ratio <= 4;
  }
  function sizeGameWindow(item, aspect) {
    if (!windowFrameHeight) windowFrameHeight = Math.max(300, Math.min(650, Math.round(window.innerHeight * 0.54)));
    if (!validAspect(aspect)) aspect = 9 / 16;
    item.openingSize = {frameHeight:windowFrameHeight, aspect:aspect};
    if (managedCapture(item)) {
      var width = Math.round(windowFrameHeight * 9 / 16);
      item.node.style.width = (width + 2) + 'px';
      item.node.classList.add('recording-slot');
      item.slot.style.height = windowFrameHeight + 'px';
      if (item.frame) {
        var drawWidth = Math.min(width, windowFrameHeight * aspect);
        var drawHeight = Math.min(windowFrameHeight, width / aspect);
        item.frame.style.width = drawWidth + 'px';
        item.frame.style.height = drawHeight + 'px';
      }
      return;
    }
    // frame-slot 是内容区。外框另有两侧各 1px 的边线，窗头和状态栏按内容排版。
    item.node.style.width = (Math.round(windowFrameHeight * aspect) + 2) + 'px';
    item.slot.style.height = windowFrameHeight + 'px';
  }

  function modeInfo(item) {
    if (item.lastRecovery) item.info.title = '上次恢复原因：' + item.lastRecovery;
    if (item.awaitingCatalog) { item.info.textContent = '等待游戏目录恢复'; return; }
    if (item.launchFailure) {
      var detail = item.launchFailure;
      var check = launchChecks[detail.category] || '请向厂商核对本次拒绝的原因。';
      item.info.textContent = (detail.kind === 'unknown' ? '请先核实厂商是否已受理原请求。' : check) +
        '需要重新测试时，点击“关闭并新开”，会为同款游戏创建新会话。';
      return;
    }
    var mode = item.game.mode === 'check' ? '本机自检' : (item.game.mode === 'demo' ? '试玩' : '厂商接入');
    item.info.textContent = item.game.provider + ' · ' + mode + (item.captureStopped ? ' · 此窗采集已停止' : '') +
      (item.spinTarget ? ' · Spin ' + (item.spinCount || 0) + '/' + item.spinTarget + ' · ' +
        (managedCapture(item) ? item.spinLabel || '等待进入游戏' : '请在录制工作台运行自动 Spin') :
        item.acknowledged && !isCheck(item.game) ? ' · 手动采集（本窗 Spin 上限为 0）' : '');
  }

  function brandOf(game) { return game.brand || game.provider; }
  function isCheck(game) { return game.id === 'connection-check' || game.mode === 'check'; }

  function managedPage() {
    return document.documentElement.dataset.fpRecorder === 'project' &&
      typeof window.__fpCaptureArm === 'function' && typeof window.__fpCaptureClose === 'function';
  }

  function managedCapture(item) {
    return managedPage() && /^tes-/.test(String(item.game.id));
  }

  function captureBinding(name, argument, isActive) {
    return new Promise(function (resolve, reject) {
      var polling;
      var deadline = setTimeout(function () {
        clearTimeout(polling);
        reject(new Error('采集服务响应超时'));
      }, name === '__fpCaptureClose' ? 60000 : 15000);
      function invoke() {
        if (isActive && !isActive()) { clearTimeout(deadline); reject(new Error('窗口已变更')); return; }
        if (typeof window[name] !== 'function') { polling = setTimeout(invoke, 100); return; }
        // 多窗归档会排队写盘。绑定已接手后等实际结果，不能因等待超过一分钟重新开放游戏。
        if (name === '__fpCaptureClose') clearTimeout(deadline);
        Promise.resolve().then(function () { return window[name](argument); }).then(function (value) {
          clearTimeout(deadline);
          resolve(value);
        }, function () { clearTimeout(deadline); reject(new Error('本地录制器未确认采集操作')); });
      }
      invoke();
    });
  }

  function endCapture(item) {
    return managedCapture(item) ? captureBinding('__fpCaptureClose', item.id) : Promise.resolve();
  }

  function windowActions(item) {
    var paused = item.stopped === 'bootstrap';
    item.reopen.hidden = !paused && !item.launchFailure && !item.legacyCapture;
    item.reopen.textContent = paused ? '重试移动版' : item.legacyCapture ? '在录制工作台打开' : '关闭并新开';
    item.reopen.disabled = !online() || item.awaitingCatalog || item.replacing || item.closingCapture || !catalog.has(String(item.game.id));
  }

  function state(item, value, label) {
    item.phase = value;
    item.status.dataset.state = value;
    item.status.textContent = label;
    windowActions(item);
    if (!item.frame || item.frame.hidden) item.placeholder.textContent = label;
  }

  function clearTimers(item) {
    clearTimeout(item.retryTimer);
    clearTimeout(item.loadTimer);
    clearTimeout(item.stableTimer);
    clearTimeout(item.heartbeatTimer);
    item.nextHeartbeat = 0;
  }

  // 分批启动首屏。慢窗可在原帧继续加载，但不能无限占用后续窗口的启动名额。
  function grantLoad(item, navigate) {
    var revision = item.revision;
    loadingWindows.add(item);
    item.loadSlotTimer = setTimeout(function () {
      if (!current(item, revision)) return;
      releaseLoad(item);
      if (item.phase === 'loading') state(item, 'loading', '本窗仍在载入，已让后续窗口开始加载');
    }, readyTimeout);
    navigate();
  }

  function startWaitingLoads() {
    while (loadingWindows.size < loadConcurrency && waitingLoads.size) {
      var entry = waitingLoads.entries().next().value;
      waitingLoads.delete(entry[0]);
      grantLoad(entry[0], entry[1]);
    }
    var activity = document.getElementById('load-activity');
    activity.hidden = !loadingWindows.size && !waitingLoads.size;
    activity.textContent = activity.hidden ? '' : '首屏加载 ' + loadingWindows.size + ' / ' + loadConcurrency + ' · 等待 ' + waitingLoads.size;
  }

  function setWindowLimits(maximum, concurrent) {
    if (!Number.isSafeInteger(maximum) || maximum < 1) return;
    maxWindows = maximum;
    var limit = Math.min(maximum, Number.isSafeInteger(concurrent) && concurrent > 0 ? concurrent : 2);
    if (loadConcurrency !== limit) {
      loadConcurrency = limit;
      startWaitingLoads();
    }
  }

  function releaseLoad(item) {
    clearTimeout(item.loadSlotTimer);
    var wasWaiting = waitingLoads.delete(item);
    if (loadingWindows.delete(item) || wasWaiting) Promise.resolve().then(startWaitingLoads);
  }

  function removeFrame(item) {
    if (item.frame) {
      if (slotObserver) slotObserver.unobserve(item.slot);
      item.frame.onload = null;
      item.frame.onerror = null;
      item.slot.removeChild(item.frame);
      item.frame = null;
    }
    item.placeholder.hidden = false;
  }

  function invalidate(item, detach) {
    item.revision++;
    releaseLoad(item);
    clearTimers(item);
    if (detach) removeFrame(item);
    return item.revision;
  }

  function current(item, revision) {
    return windows.get(item.id) === item && item.revision === revision;
  }

  function pauseOffline(item) {
    if (item.closingCapture) return;
    if (item.launchFailure) {
      if (item.replacing) {
        invalidate(item, false);
        item.replacing = false;
        showLaunchFailure(item, '网络已断开，旧窗关闭结果待确认。联网后可手动重开。');
      }
      return;
    }
    if (item.stopped === 'expired' && item.phase === 'requesting') {
      stopRecovery(item, 'expired', '原会话已失效，联网后可关闭此窗并重新打开。');
      return;
    }
    if (item.stopped || item.phase === 'offline' || item.awaitingCatalog) return;
    invalidate(item, false);
    state(item, 'offline', '浏览器已离线，恢复网络后重连');
  }

  function stopRecovery(item, value, message) {
    invalidate(item, false);
    item.stopped = value;
    item.nextOperation = null;
    item.retryAt = 0;
    state(item, value === 'expired' ? 'expired' : 'failed', message);
    save();
    finishFailedAutomation(item);
  }

  function finishFailedAutomation(item) {
    if (!item.automatic || !managedCapture(item) || item.finishingFailure || item.closingCapture) return;
    item.finishingFailure = true;
    var endpoint = '/api/windows/' + item.id + '/spin';
    request(endpoint,'POST',{action:'fail_setup',reason:'setup_failed',cause:item.stopped || 'failed'}).then(function (run) {
      if (run.spinMode !== 'dynamic' && run.entered && run.phase === 'ready' && run.confirmed < run.target && item.lastCaptureBatch)
        return request(endpoint,'POST',{action:'fail',batch:item.lastCaptureBatch,expected:run.confirmed,reason:'game_stalled'});
      return run;
    }).catch(function (error) {
      if (error.status !== 404 && error.status !== 410) throw error;
      return null;
    }).then(function (run) {
      if (windows.get(item.id) !== item) return;
      item.finishingFailure = false;
      if (run && run.launchRejected && !item.acknowledged && item.launchFailure && item.launchFailure.kind==='rejected') {
        closeWindow(item);
        return;
      }
      // 刷新后以原窗已确认次数恢复进度。旧导航的采集缺口不能覆盖本次会话失效原因。
      if (run && Number.isSafeInteger(run.confirmed) && run.target === item.spinTarget) {
        item.spinCount = run.confirmed;
        item.spinLabel = run.pendingAttempt ? '等待核对本局回执' : '已保留本窗进度';
        modeInfo(item);
      }
      if (item.stopped === 'expired' && item.acknowledged) {
        state(item, 'expired', '原游戏会话已失效。请保存此窗后按原任务续抓。');
        return;
      }
      if (run && ['failed','saving','completed'].indexOf(run.phase) >= 0) {
        if (!item.launchFailure) state(item, 'failed', run.failureDetail || '已保留窗口与录制，等待处理。');
        return;
      }
      if (run && run.spinMode === 'dynamic') {
        item.retainCapture = true;
        if (item.launchFailure) return;
      }
      if (run && (item.retainCapture || item.acknowledged && item.lastCaptureBatch)) {
        item.stopped = null;
        item.launchFailure = null;
        retry(item, '已保留采集窗口', item.acknowledged ? 'resume' : 'launch', Date.now()+30000);
      } else {
        state(item,'failed','服务端尚未确认采集结束，已保留本窗和录制。');
      }
    }).catch(function () {
      setTimeout(function () {
        item.finishingFailure = false;
        if (windows.get(item.id) === item) finishFailedAutomation(item);
      },5000);
    });
  }

  function retry(item, reason, operation, scheduledAt) {
    if (item.stopped || item.launchFailure || item.closingCapture || item.phase === 'retry') return;
    item.lastRecovery = String(reason).slice(0,180);
    invalidate(item, false);
    item.nextOperation = operation || item.nextOperation || (item.acknowledged ? 'resume' : 'launch');
    if (item.acknowledged && item.node.dataset.rewardSession) item.nextOperation = 'resume';
    if (!online()) { save(); pauseOffline(item); return; }
    if (item.attempts >= retryLimit && !item.retainCapture && (!item.spinTarget || !item.node.dataset.captureBatch || item.phase === 'requesting')) {
      stopRecovery(item, 'exhausted', reason + '。已达连接重试上限。');
      return;
    }
    var delay = Math.round(1000 * Math.pow(2, Math.min(5,item.attempts)) * (0.8 + Math.random() * 0.4));
    if (item.nextOperation === 'renew') delay = Math.max(delay, item.renewAfter - Date.now());
    if (scheduledAt) delay = Math.max(0, Math.min(300000, scheduledAt - Date.now()));
    item.retryAt = Date.now() + delay;
    save();
    var revision = item.revision;
    var next = item.attempts + 1;
    state(item, 'retry', reason + '，约 ' + Math.max(1, Math.round(delay / 1000)) + ' 秒后重试（' + next + (item.spinTarget ? '' : '/' + retryLimit) + '）');
    item.retryTimer = setTimeout(function () {
      if (!current(item, revision)) return;
      if (!online()) { pauseOffline(item); return; }
      item.attempts = next;
      connect(item);
    }, delay);
  }

  function markStableLater(item, revision) {
    clearTimeout(item.stableTimer);
    item.stableTimer = setTimeout(function () {
      if (current(item, revision) && (item.phase === 'ready' || item.phase === 'unconfirmed') && item.attempts) {
        item.attempts = 0;
        save();
      }
    }, stablePeriod);
  }

  function scheduleHeartbeat(item, revision) {
    if (!item.game.heartbeat) return;
    item.nextHeartbeat = Date.now() + heartbeatPeriod;
    item.heartbeatTimer = setTimeout(function () { heartbeat(item, revision); }, heartbeatPeriod);
  }

  function heartbeat(item, revision) {
    if (!current(item, revision) || !item.nextHeartbeat) return;
    clearTimeout(item.heartbeatTimer);
    item.nextHeartbeat = 0;
    if (!online()) { pauseOffline(item); return; }
    request('/api/windows/' + item.id + '/heartbeat', 'POST', {gameId: item.game.id}).then(function () {
      if (current(item, revision)) scheduleHeartbeat(item, revision);
    }, function (error) {
      if (!current(item, revision)) return;
      if (error.status === 409 || error.status === 401 || error.status === 404 || error.status === 410) {
        stopRecovery(item, 'expired', '原会话已失效，请关闭此窗口后重新开窗。');
      } else if (error.retryable) {
        retry(item, '会话保活失败，' + error.message);
      } else {
        stopRecovery(item, 'failed', '会话保活失败，' + error.message);
      }
    });
  }

  function showFrame(item, data) {
    if (holdLegacy(item)) return;
    var url;
    try { url = new URL(data.url, location.href); } catch (_) {}
    if (!data.url || !url || (url.protocol !== 'https:' && url.protocol !== 'http:') || url.username || url.password) {
      throw failure('工作台返回了无效的游戏地址', false);
    }
    if (data.recovery !== 'resume' && data.recovery !== 'reopen') throw failure('工作台返回了未知的恢复方式', false);
    // 新地址校验通过后，才替换当前游戏画面。
    var revision = invalidate(item, true);
    var frame = document.createElement('iframe');
    frame.name = (item.ppMobile && item.game.brand === 'PP' ? 'fp-pp-mobile-' : 'fp-') + item.id;
    frame.dataset.windowId = item.id;
    frame.dataset.gameId = item.game.id;
    frame.dataset.frameToken = randomId();
    item.spinTarget = data.spinTarget || 0;
    item.automatic = item.spinTarget > 0;
    item.node.dataset.spinTarget = String(item.spinTarget);
    item.node.dataset.gameReady = 'false';
    delete item.node.dataset.captureBatch;
    item.frame = frame;
    item.spinLabel = '';
    if (managedCapture(item)) {
      frame.tabIndex = -1;
      sizeGameWindow(item, item.openingSize.aspect);
    }
    item.signals = data.signals === true;
    item.readyBeforeLoad = false;
    item.origins = Array.isArray(data.origins) ? data.origins : [];
    item.acknowledged = true;
    item.operationId = null;
    item.renewOperationId = null;
    item.nextOperation = null;
    save();
    modeInfo(item);
    frame.title = item.title;
    frame.allowFullscreen = true;
    frame.setAttribute('allow', 'autoplay; fullscreen');
    frame.setAttribute('referrerpolicy', 'no-referrer');
    var navigating = false;
    function watchLoad() {
      clearTimeout(item.loadTimer);
      // 自动采集的加载进度、超时和剩余重试次数由同一窗口的录制器统一计时。
      if (item.spinTarget && managedCapture(item) && item.node.dataset.captureBatch) return;
      item.loadTimer = setTimeout(function () {
        if (current(item, revision)) recoverFrame(item, item.signals ? '等待游戏确认连接超时' : '等待页面载入超时');
      }, readyTimeout);
    }
    frame.onload = function () {
      if (!navigating || !current(item, revision) || item.frame !== frame) return;
      try {
        if (frame.contentWindow.location.href === 'about:blank') return;
      } catch (_) { /* 跨域游戏已经开始导航。 */ }
      if (item.phase === 'ready' && item.readyBeforeLoad) {
        item.readyBeforeLoad = false;
        return;
      }
      if (item.signals) {
        if (item.phase === 'ready') {
          // 已确认的页面自行重新导航后，等待新页面确认；重复 load 不延长超时。
          clearTimeout(item.stableTimer);
          watchLoad();
        }
        state(item, 'waiting', '页面已载入，等待游戏确认连接');
      } else {
        clearTimeout(item.loadTimer);
        state(item, 'unconfirmed', '页面已载入 · 游戏状态待确认');
        if (!managedCapture(item)) markStableLater(item, revision);
      }
    };
    frame.onerror = function () {
      if (navigating && current(item, revision) && item.frame === frame) recoverFrame(item, '游戏页面加载失败');
    };
    function navigate() {
      if (!current(item, revision)) return;
      if (holdLegacy(item)) return;
      if (!online()) { pauseOffline(item); return; }
      navigating = true;
      frame.hidden = false;
      item.placeholder.hidden = true;
      state(item, 'loading', '正在载入游戏页面');
      watchLoad();
      frame.src = url.href;
      if (!frame.parentNode) item.slot.appendChild(frame);
      if (item.automatic && managedCapture(item)) {
        // 给屏幕外的各个游戏保留独立的绘制区域，保持文档、逻辑尺寸与原窗位。
        frame.style.setProperty('--fp-render-x',(Array.prototype.indexOf.call(grid.children,item.node)*16)+'px');
        syncRecordingSlot(item);
        if (slotObserver) slotObserver.observe(item.slot);
      }
      scheduleHeartbeat(item, revision);
    }
    if (!managedCapture(item)) { navigate(); return; }
    state(item, 'arming', '正在为此窗口准备采集');
    item.placeholder.textContent = '正在为此窗口准备采集';
    frame.hidden = true;
    item.slot.appendChild(frame);
    captureBinding('__fpCaptureArm', frame, function () { return current(item, revision); }).then(function (result) {
      if (!current(item, revision)) return;
      if (result && result.status === 'stopped') {
        item.captureStopped = true;
        removeFrame(item);
        state(item,'failed','此窗录制已结束，请关闭后重新打开。');
        modeInfo(item);
        return;
      }
      if (!result || result.status !== 'recording' || !isId(result.id)) {
        throw new Error('采集未确认');
      }
      item.captureStopped = false;
      item.node.dataset.captureBatch = result.id;
      item.lastCaptureBatch = result.id;
      modeInfo(item);
      if (item.spinTarget > 0) {
        state(item, 'queued', '等待前面的游戏加载');
        waitingLoads.set(item, navigate);
        startWaitingLoads();
      } else {
        navigate();
      }
    }).catch(function () {
      if (!current(item, revision)) return;
      removeFrame(item);
      retry(item, '本地录制器未确认开始采集，游戏尚未载入', 'resume');
    });
  }

  function recoverFrame(item, reason, expired) {
    var needsEntry = !item.node.dataset.rewardSession && item.game.renew === true && (expired || item.attempts > 0);
    retry(item, reason, needsEntry ? 'renew' : 'resume');
  }

  function holdLegacy(item) {
    if (/^tes-/.test(item.game.id) && !managedPage()) {
      item.legacyCapture = true;
      removeFrame(item);
      item.info.textContent='点击后先关闭旧测试会话，再在录制工作台打开同款游戏的新会话。';
      state(item,'unavailable','旧窗口已暂停，等待选择。');
      return true;
    }
    return false;
  }

  function connect(item) {
    if (holdLegacy(item)) return;
    if (item.launchFailure) { showLaunchFailure(item); return; }
    if (item.stopped === 'bootstrap') {
      state(item,'unavailable',item.lastRecovery);
      return;
    }
    if (item.stopped) {
      var expired = item.stopped === 'expired';
      state(item, expired ? 'expired' : 'failed', expired ? '原会话已失效，请关闭此窗。' : '此窗已停止自动恢复，请检查连接后重新开窗。');
      finishFailedAutomation(item);
      return;
    }
    if (!online()) { pauseOffline(item); return; }
    var revision = invalidate(item, false);
    item.retryAt = 0;
    var renew = item.nextOperation === 'renew' && item.game.renew === true && !item.node.dataset.rewardSession;
    var operation = item.acknowledged ? (renew ? 'renew' : 'resume') : 'launch';
    item.nextOperation = operation;
    var body = {gameId: item.game.id};
    if (operation !== 'launch') {
      var key = operation === 'renew' ? 'renewOperationId' : 'operationId';
      if (!item[key]) item[key] = randomId();
      body.operationId = item[key];
    }
    save();
    state(item, 'requesting', operation === 'launch' ? '正在获取启动地址' : '正在恢复游戏连接');
    request('/api/windows/' + item.id + '/' + operation, 'POST', body).then(function (data) {
      if (!isCheck(item.game) && operation !== 'resume') vendorStatus.refresh();
      if (!current(item, revision)) return;
      if (!online()) { pauseOffline(item); return; }
      if (operation === 'renew') item.renewAfter = Date.now() + 5500;
      showFrame(item, data);
    }).catch(function (error) {
      if (!isCheck(item.game) && operation !== 'resume') vendorStatus.refresh();
      if (!current(item, revision)) return;
      if (operation === 'launch' && item.game.renew === true) {
        item.launchFailure = classifyLaunchFailure(error);
        if (item.launchFailure) { showLaunchFailure(item); save(); return; }
      }
      if (operation === 'resume' && !managedCapture(item) && error.status === 410 && !item.replacedOnce && !item.spinTarget && item.game.renew === true &&
          (error.code === 'WINDOW_GONE' || error.message === '服务中已无原窗口，请重新开窗。')) {
        replaceMissingWindow(item);
      } else if (operation !== 'launch' && (error.status === 404 || error.status === 410 ||
          (item.game.heartbeat && (error.status === 401 || (error.status === 409 && !error.retryable))))) {
        stopRecovery(item, 'expired', '原会话已失效，请关闭此窗口后重新开窗。');
      } else if (operation === 'renew' && error.status === 429 &&
          (error.code === 'TES_RENEW_COOLDOWN' || error.message === '请在上次申请完成 5 秒后重新申请入口。')) {
        // 服务端在签发前拒绝了冷却期请求，原操作编号保存的是该拒绝结果。
        item.renewAfter = Date.now() + 5500;
        item.renewOperationId = null;
        retry(item, '游戏入口正在冷却', operation);
      } else if (error.retryable) {
        retry(item, error.message, operation);
      } else {
        stopRecovery(item, 'failed', error.message);
      }
    });
  }

  function replaceMissingWindow(item) {
    var revision = invalidate(item, false);
    item.replacedOnce = true;
    item.stopped = 'expired';
    item.nextOperation = null;
    save();
    state(item, 'requesting', '原会话已失效，正在确认关闭并恢复采集窗口');
    endCapture(item).then(function () {
      if (current(item, revision)) return request('/api/windows/' + item.id, 'DELETE');
    }).then(function () {
      if (!current(item, revision)) return;
      if (!online()) { stopRecovery(item, 'expired', '原会话已关闭，浏览器离线。请联网后重新开窗。'); return; }
      removeFrame(item);
      windows.delete(item.id);
      item.id = randomId();
      item.node.dataset.windowId = item.id;
      delete item.node.dataset.rewardSession;
      windows.set(item.id, item);
      item.acknowledged = false;
      item.stopped = null;
      item.operationId = item.renewOperationId = null;
      item.renewAfter = 0;
      connect(item);
    }).catch(function () {
      if (current(item, revision)) stopRecovery(item, 'expired', '原会话关闭未确认，已暂停自动恢复。请关闭此窗后检查服务。');
    });
  }

  function classifyLaunchFailure(error) {
    if (error.code === 'TES_LAUNCH_UNKNOWN' ||
        (!error.code && error.status === 409 && error.message.indexOf('TES 启动结果待核实') === 0)) {
      return {kind: 'unknown'};
    }
    var legacyCode = /^TES 拒绝启动游戏，返回代码 (-?[0-9]+)。/.exec(error.message);
    var rejected = error.code === 'TES_REJECTED' || (!error.code && error.status === 422 && legacyCode);
    if (!rejected) return null;
    return {kind: 'rejected',
      vendorCode: Number.isSafeInteger(error.vendorCode) ? error.vendorCode : (legacyCode ? Number(legacyCode[1]) : null),
      category: Object.prototype.hasOwnProperty.call(launchChecks, error.category) ? error.category : ''
    };
  }

  function showLaunchFailure(item, message) {
    var detail = item.launchFailure;
    var summary = detail.kind === 'unknown' ? '启动结果待核实，此窗尚未取得启动地址。' :
      'FP 已拒绝启动' + (Number.isSafeInteger(detail.vendorCode) ? '，返回代码 ' + detail.vendorCode : '') + '。';
    state(item, 'failed', message || '未进入游戏 · ' + summary);
    item.placeholder.textContent = summary;
    modeInfo(item);
    finishFailedAutomation(item);
  }

  function reopenWindow(item) {
    var game = catalog.get(String(item.game.id));
    if (item.stopped === 'bootstrap' && game && online() && !item.closingCapture) {
      item.stopped=null;
      item.nextOperation='resume';
      connect(item);
      return;
    }
    if (item.legacyCapture && game && online() && !item.replacing && !captureCommands.busy()) {
      item.replacing = true;
      item.close.disabled = true;
      state(item,'reopening','正在确认旧会话已关闭…');
      request('/api/windows/'+item.id,'DELETE').then(function () {
        return captureCommands.submit({action:'open',gameId:game.id,quantity:1},item.id);
      }).then(function (opened) {
        if (opened) { removeWindow(item); save(); reflectControls(); }
        else state(item,'unavailable','旧会话已关闭。可再次点击，重试同一开窗操作。');
      }).catch(function () { state(item,'unavailable','旧会话关闭尚未确认，请重试。'); }).then(function () {
        item.replacing=false; item.close.disabled=false; windowActions(item);
      });
      return;
    }
    if (!game || !online() || !item.launchFailure || item.replacing || item.closingCapture) return;
    item.replacing = true;
    var revision = item.revision;
    state(item, 'reopening', '正在关闭旧窗口，确认关闭后新开测试会话…');
    endCapture(item).then(function () {
      if (current(item, revision)) return request('/api/windows/' + item.id, 'DELETE');
    }).then(function () {
      if (!current(item, revision)) return;
      item.replacing = false;
      if (!online()) { showLaunchFailure(item, '旧窗口已关闭。联网后可手动新开测试会话。'); return; }
      if (!catalog.has(String(game.id))) { showLaunchFailure(item, '旧窗口已关闭，此游戏暂时未列入目录。'); return; }
      removeWindow(item);
      connect(addWindow(catalog.get(String(game.id)), {id: randomId()}));
      reflectControls();
    }).catch(function (error) {
      if (!current(item, revision)) return;
      item.replacing = false;
      showLaunchFailure(item, '旧窗口关闭未确认，尚未新开。' + error.message);
    });
  }

  function closeOnServer(id) {
    if (!online() || !closeQueue.has(id)) return Promise.resolve();
    if (closing.has(id)) return closing.get(id);
    var pending = request('/api/windows/' + id, 'DELETE').then(function () {
      closeQueue.delete(id);
      closing.delete(id);
      closeAttempts.delete(id);
      save();
    }, function (error) {
      closing.delete(id);
      var attempts = closeAttempts.get(id) || 0;
      if (error.retryable && online()) {
        closeAttempts.set(id, attempts + 1);
        setTimeout(function () { closeOnServer(id); }, 1000 * Math.pow(2, Math.min(attempts,5)));
      }
    });
    closing.set(id,pending);
    return pending;
  }

  function flushClosed() { closeQueue.forEach(closeOnServer); }

  function removeWindow(item) {
    invalidate(item, true);
    windows.delete(item.id);
    if (!windows.size) windowFrameHeight = 0;
    if (managedCapture(item) && item.node.nextElementSibling) {
      var hole = element('div','recording-hole');
      hole.setAttribute('aria-hidden','true');
      hole.style.width = item.node.offsetWidth + 'px';
      hole.style.height = item.node.offsetHeight + 'px';
      grid.replaceChild(hole,item.node);
    } else grid.removeChild(item.node);
    while (grid.lastElementChild && grid.lastElementChild.classList.contains('recording-hole')) {
      grid.removeChild(grid.lastElementChild);
    }
    refreshWindowList();
  }

  function closeWindow(item) {
    if (item.closingCapture || item.replacing) return;
    function finish() {
      item.captureSaved = true;
      closeQueue.add(item.id);
      save();
      // 先持久记录关闭意图。在线时等服务端释放队列窗位，再删除用户看到的窗格。
      closeOnServer(item.id).then(function () {
        if (windows.get(item.id) === item) removeWindow(item);
        save();
        reflectControls();
      });
    }
    item.closingCapture = true;
    item.close.disabled = true;
    if (!managedCapture(item)) { finish(); return; }
    invalidate(item, false);
    item.node.dataset.captureEnding = 'true';
    if (item.frame) {
      item.frame.style.pointerEvents = 'none';
      item.frame.tabIndex = -1;
      if (document.activeElement === item.frame) item.frame.blur();
    }
    state(item, 'closing', '正在结束本窗采集并保存…');
    endCapture(item).then(finish, function () {
      item.closingCapture = false;
      item.close.disabled = false;
      state(item, 'failed', '本地录制器尚未确认保存，请检查后再次关闭此窗。');

    });
  }

  function addWindow(game, record, awaitingCatalog) {
    var item = {
      id: record.id, game: game, acknowledged: record.acknowledged === true, spinTarget:record.spinTarget || 0,
      automatic:record.automatic === true || record.spinTarget > 0,
      ppMobile:record.ppMobile === true,
      lastCaptureBatch:isId(record.lastCaptureBatch) ? record.lastCaptureBatch : null,
      lastRecovery:typeof record.lastRecovery === 'string' ? record.lastRecovery.slice(0,180) : '',
      operationId: isId(record.operationId) ? record.operationId : null,
      renewOperationId: record.nextOperation === 'renew' && isId(record.renewOperationId) ? record.renewOperationId : null,
      nextOperation: ['launch', 'resume', 'renew'].indexOf(record.nextOperation) >= 0 ? record.nextOperation : null,
      attempts: Number.isInteger(record.attempts) ? Math.max(0, Math.min(retryLimit, record.attempts)) : 0,
      retryAt: Number.isFinite(record.retryAt) ? record.retryAt : 0, renewAfter: 0,
      stopped: ['failed', 'expired', 'exhausted', 'bootstrap'].indexOf(record.stopped) >= 0 ? record.stopped : null,
      replacedOnce: record.replacedOnce === true, revision: 0, frame: null, awaitingCatalog: !!awaitingCatalog
    };
    if (!item.acknowledged && record.launchFailure &&
        (record.launchFailure.kind === 'rejected' || record.launchFailure.kind === 'unknown')) {
      var saved = record.launchFailure;
      item.launchFailure = {kind: saved.kind, vendorCode: Number.isSafeInteger(saved.vendorCode) ? saved.vendorCode : null,
        category: Object.prototype.hasOwnProperty.call(launchChecks, saved.category) ? saved.category : ''};
    }
    serial++;
    item.number = serial;
    item.title = '窗口 ' + serial + ' · ' + game.name;
    item.node = element('article', 'game-window');
    item.node.dataset.windowId = item.id;
    item.node.dataset.gameId = game.id;
    item.node.dataset.spinTarget = String(item.spinTarget);
    if (item.acknowledged && item.spinTarget && (record.rewardSession === 'pending' || /^[a-f0-9]{64}$/.test(record.rewardSession)))
      item.node.dataset.rewardSession = record.rewardSession;
    item.node.setAttribute('aria-label', item.title);
    var header = element('div', 'window-header');
    var name = element('div', 'window-name');
    name.appendChild(element('span', 'window-number', serial < 10 ? '0' + serial : String(serial)));
    item.cover = element('span', 'window-cover');
    if (window.gameCover && !isCheck(game)) item.cover.appendChild(window.gameCover.create(game));
    name.appendChild(item.cover);
    item.heading = element('h3', '', game.name);
    name.appendChild(item.heading);
    var actions = element('div', 'window-actions');
    item.reopen = button('window-reopen', '关闭并新开', function () { reopenWindow(item); });
    item.reopen.hidden = true;
    actions.appendChild(item.reopen);
    item.close = button('window-close', '关闭', function () { closeWindow(item); });
    actions.appendChild(item.close);
    header.appendChild(name);
    header.appendChild(actions);
    item.slot = element('div', 'frame-slot');
    item.placeholder = element('p', '');
    item.placeholder.setAttribute('aria-hidden', 'true');
    item.slot.appendChild(item.placeholder);
    var footer = element('div', 'window-footer');
    item.status = element('span', 'window-state');
    item.status.setAttribute('role', 'status');
    item.info = element('span', 'window-info');
    footer.appendChild(item.status);
    footer.appendChild(item.info);
    item.node.appendChild(header);
    item.node.appendChild(item.slot);
    item.node.appendChild(footer);
    sizeGameWindow(item, record.openingSize && record.openingSize.aspect);
    var vacant = managedCapture(item) && grid.querySelector('.recording-hole');
    if (vacant) grid.replaceChild(item.node,vacant);
    else grid.appendChild(item.node);
    windows.set(item.id, item);
    refreshWindowList();
    modeInfo(item);
    return item;
  }

  function restoreAvailable() {
    windows.forEach(function (item) {
      windowActions(item);
      if (!item.awaitingCatalog) return;
      var game = catalog.get(String(item.game.id));
      if (!game) return;
      item.awaitingCatalog = false;
      item.game = game;
      item.node.dataset.gameId = game.id;
      item.heading.textContent = game.name;
      item.cover.textContent = '';
      if (window.gameCover && !isCheck(game)) item.cover.appendChild(window.gameCover.create(game));
      item.title = '窗口 ' + item.number + ' · ' + game.name;
      item.node.setAttribute('aria-label', item.title);
      modeInfo(item);
      restoreConnection(item);
    });
  }

  function frameSignal(item, kind) {
    if (item.phase === 'retry' && kind === 'expired' && item.game.renew === true && !item.node.dataset.rewardSession && item.nextOperation === 'resume') {
      item.nextOperation = 'renew';
      save();
      return;
    }
    if (['loading', 'waiting', 'unconfirmed', 'ready'].indexOf(item.phase) < 0) return;
    if (kind === 'ready') {
      item.readyBeforeLoad = item.phase === 'loading' || item.phase === 'ready';
      if (item.phase === 'ready') return;
      clearTimeout(item.loadTimer);
      releaseLoad(item);
      state(item, 'ready', '游戏已连接');
      if (item.node.dataset.gameReady !== 'true') {
        item.node.dataset.gameReady = 'true';
        if (managedCapture(item) && typeof window.__fpCaptureEntered === 'function')
          window.__fpCaptureEntered(item.id,item.node.dataset.captureBatch).catch(function () {});
        refreshWindowList();
      }
      markStableLater(item, item.revision);
    } else if (kind === 'disconnected' || kind === 'expired') {
      recoverFrame(item, kind === 'expired' ? '游戏会话已过期' : '游戏连接中断', kind === 'expired');
    }
  }

  window.addEventListener('vendor-console:frame-signal', function (event) {
    var data = event.detail;
    var item = data && windows.get(data.windowId);
    if (!item || !item.frame || item.frame.dataset.frameToken !== data.frameToken) return;
    var rewardKey = typeof data.rewardKey === 'string' && /^[a-f0-9]{64}$/.test(data.rewardKey) ? data.rewardKey : '';
    if (data.kind === 'reward-session-pending' || data.kind === 'reward-session-settled' ||
        (data.kind === 'spin-timeout-reload' && data.sameRewardSession === true)) {
      if (!item.acknowledged || !item.spinTarget || !managedCapture(item) || !data.batch || data.batch !== item.node.dataset.captureBatch) return;
      var locked = item.node.dataset.rewardSession;
      if (data.kind === 'reward-session-settled') {
        if (rewardKey && locked === rewardKey) { delete item.node.dataset.rewardSession; save(); }
        return;
      }
      if (!locked && (rewardKey || data.kind === 'spin-timeout-reload')) {
        // 旧录制器只标记「沿用本局」，没有父局证据时保留到原窗关闭。
        item.node.dataset.rewardSession = rewardKey || 'pending';
        if (item.nextOperation === 'renew' && item.phase === 'retry') item.nextOperation = 'resume';
        save();
      }
      if (data.kind === 'reward-session-pending') return;
    }
    if (data.kind === 'bootstrap-missing' || data.kind === 'bootstrap-mobile-missing') {
      if (!item.automatic || !managedCapture(item) || item.game.brand !== 'PP' ||
          item.node.dataset.gameReady === 'true' || ['loading','unconfirmed','waiting'].indexOf(item.phase)<0) return;
      var canSwitch = !item.ppMobile && data.kind === 'bootstrap-missing';
      invalidate(item,true);
      item.ppMobile = true;
      item.nextOperation = 'resume';
      if (canSwitch && planner.canReload()) {
        item.lastRecovery = '桌面启动脚本返回 HTTP 404，正在使用原版移动入口';
        save();
        connect(item);
      } else {
        item.lastRecovery = canSwitch ? '桌面启动脚本返回 HTTP 404，自动刷新已关闭。可手动尝试移动版。' :
          '启动脚本仍返回 HTTP 404，已暂停自动刷新。可手动重试移动版。';
        item.stopped = 'bootstrap';
        item.spinLabel = item.lastRecovery;
        item.retryAt = 0;
        state(item,'unavailable',item.lastRecovery);
        modeInfo(item);
        save();
      }
      return;
    }
    if (data.kind === 'capture-entry-reload') {
      if (!item.node.dataset.rewardSession && item.acknowledged && item.spinTarget && managedCapture(item) && data.batch && data.batch===item.node.dataset.captureBatch &&
          ['loading','waiting','unconfirmed','ready'].indexOf(item.phase)>=0)
        retry(item,'补录干净入场，沿用本窗钱包',item.game.renew===true?'renew':'resume');
      return;
    }
    if (data.kind === 'spin-timeout-reload') {
      if (item.acknowledged && item.spinTarget && managedCapture(item) &&
          data.batch && data.batch === item.node.dataset.captureBatch &&
          ['loading','waiting','unconfirmed','ready'].indexOf(item.phase) >= 0) {
        var renew = !item.node.dataset.rewardSession && data.preserveRound !== true && item.game.renew === true &&
          (data.settledEntry === true || data.attempt > 1 && item.node.dataset.gameReady !== 'true');
        retry(item, (typeof data.reason === 'string' ? data.reason.slice(0,70) : 'Spin 等待超时') +
          (renew ? '，正为原钱包更新游戏入口' : '，正在恢复原游戏会话') + '（第 ' + data.attempt + ' 次）', renew ? 'renew' : 'resume');
      }
      return;
    }
    frameSignal(item, data.kind);
  });

  window.addEventListener('vendor-console:spin-progress', function (event) {
    var d = event.detail, item = d && windows.get(d.windowId);
    if (!item || !item.spinTarget || (d.frameToken && (!item.frame || item.frame.dataset.frameToken !== d.frameToken))) return;
    item.spinCount = d.confirmed;
    item.spinLabel = d.label;
    modeInfo(item);
  });

  window.addEventListener('vendor-console:game-aspect', function (event) {
    var data = event.detail, item = data && windows.get(data.windowId);
    if (!item || !item.frame || item.frame.dataset.frameToken !== data.frameToken || !validAspect(data.aspect)) return;
    if (Math.abs(item.openingSize.aspect - data.aspect) * windowFrameHeight < 1) return;
    sizeGameWindow(item, data.aspect);
    save();
  });

  window.addEventListener('message', function (event) {
    var type = event.data && event.data.type;
    if (type !== 'vendor-console:ready' && type !== 'vendor-console:disconnected' && type !== 'vendor-console:expired') return;
    windows.forEach(function (item) {
      if (item.signals && item.frame && item.frame.contentWindow === event.source && item.origins.indexOf(event.origin) >= 0) {
        frameSignal(item, type.slice('vendor-console:'.length));
      }
    });
  });

  function restoreConnection(item) {
    // 仅在恢复总页时尝试一次。原窗失效时停下来，不自动换钱包。
    if (resumableStop(item)) {
      resumeStopped(item);
      return;
    }
    if (holdLegacy(item)) return;
    if (item.retryAt && !item.stopped && !item.launchFailure) {
      retry(item, '正在恢复先前连接', item.nextOperation, item.retryAt);
    } else {
      connect(item);
    }
  }

  function restoreWindows() {
    if (Array.isArray(restored.closed)) restored.closed.filter(isId).forEach(function (id) { closeQueue.add(id); });
    var items = [];
    if (Array.isArray(restored.windows)) {
      // 旧记录中第三窗起可能是紧凑尺寸，统一采用仍在使用的第一张标准窗的游戏高度。
      var reference = restored.windows.find(function (record) {
        var size = record && record.openingSize;
        return size && !size.compact && isId(record.id) && !closeQueue.has(record.id) &&
          Number.isFinite(size.frameHeight) && size.frameHeight >= 300 && size.frameHeight <= 650;
      });
      if (reference) windowFrameHeight = reference.openingSize.frameHeight;
      restored.windows.forEach(function (record) {
        if (!record || !isId(record.id) || windows.has(record.id) || closeQueue.has(record.id)) return;
        if (typeof record.gameId !== 'string' && typeof record.gameId !== 'number') return;
        var game = catalog.get(String(record.gameId));
        if (game) {
          items.push(addWindow(game, record));
        } else {
          var item = addWindow({id: record.gameId, name: String(record.gameId)}, record, true);
          state(item, 'unavailable', '游戏暂时未列入目录，刷新目录后可恢复。');
        }
      });
    }
    started = true;
    document.documentElement.dataset.windowsRestored = 'true';
    save();
    items.forEach(restoreConnection);
    flushClosed();
    refreshWindowList();
  }

  function loadCatalog() {
    if (!tabId || catalogBusy) return;
    catalogBusy = true;
    reloadCatalog.disabled = true;
    notice.textContent = '';
    request('/api/catalog', 'GET').then(function (data) {
      if (!Array.isArray(data.games) || !Number.isSafeInteger(data.maxWindows) || data.maxWindows < 1 ||
          data.games.some(function (game) { return !game || !game.id || !game.name; })) throw failure('游戏目录格式无效', false);
      setWindowLimits(data.maxWindows, data.loadConcurrency);
      var conversionLink = document.getElementById('conversion-link');
      if (conversionLink) {
        var conversionReady = data.conversionAvailable === true;
        document.documentElement.dataset.conversionAllowed=String(conversionReady);
        [conversionLink,document.getElementById('history-conversion-link')].forEach(function (link) {
          link.setAttribute('aria-disabled',String(!conversionReady));
          if (conversionReady) {
            link.href=link.dataset.url; link.target='_blank'; link.removeAttribute('title');
          } else {
            link.removeAttribute('href'); link.removeAttribute('target'); link.title='仅管理员 a-lei 可进入游戏转换台';
          }
        });
        document.getElementById('conversion-arrow').hidden=!conversionReady;
      }
      catalog.clear();
      var channels = [[], [], [], []];
      data.games.forEach(function (game) {
        var rank = 1;
        if (isCheck(game)) rank = 3;
        else if (String(game.id).indexOf('tes-') === 0) rank = 0;
        else if (game.mode === 'demo') rank = 2;
        channels[rank].push(game);
      });
      [].concat.apply([], channels).forEach(function (game) {
        catalog.set(String(game.id), game);
      });
      planner.catalogChanged();
      if (!catalog.size) {
        notice.textContent = data.warning || '游戏目录为空，可在厂商接入配置完成后重新读取。';
      } else {
        notice.textContent = data.warning || '';
      }
      if (!started) restoreWindows();
      else restoreAvailable();
      catalogBusy = false;
      reloadCatalog.disabled = false;
      reflectControls();
      captureCommands.expose();
      vendorStatus.refresh();
    }).catch(function (error) {
      catalogBusy = false;
      if (!catalog.size) {
        gameSelect.options.length = 0;
        gameSelect.add(new Option('游戏目录读取失败', ''));
      }
      notice.textContent = error.message;
      reloadCatalog.disabled = false;
      reflectControls();
    });
  }

  document.getElementById('launcher').addEventListener('submit', function (event) {
    event.preventDefault();
  });
  document.getElementById('open-check').addEventListener('click', function () {
    var game = catalog.get(gameSelect.value);
    if (!game || !isCheck(game) || !online() || !started || windows.size >= maxWindows) return;
    connect(addWindow(game, {id: randomId()}));
    reflectControls();
  });
  reloadCatalog.addEventListener('click', loadCatalog);
  captureBrowser.addEventListener('click', function () {
    if (planner.hasArchive(gameSelect.value))
      request('/api/capture/directory','POST',{gameId:gameSelect.value}).catch(function (error) { notice.textContent=error.message; });
  });
  document.getElementById('layout-auto').addEventListener('click', function () { setLayout('auto'); });
  document.getElementById('layout-single').addEventListener('click', function () { setLayout('single'); });
  window.addEventListener('offline', function () {
    windows.forEach(function (item) { pauseOffline(item); windowActions(item); });
    reflectControls();
  });
  window.addEventListener('online', function () {
    reflectControls();
    if (!started) loadCatalog();
    windows.forEach(function (item) {
      if (item.phase === 'offline') retry(item, '浏览器网络已恢复');
      else windowActions(item);
    });
    flushClosed();
  });
  document.addEventListener('visibilitychange', function () {
    if (document.hidden || !online()) return;
    windows.forEach(function (item) {
      if (item.nextHeartbeat && item.nextHeartbeat <= Date.now()) heartbeat(item, item.revision);
    });
    flushClosed();
  });

  function launchCaptured(gameId,ids,automatic) {
    var game = catalog.get(gameId);
    var missing = ids.filter(function (id) { return !windows.has(id); });
    if (!game || !started || !online() || !managedPage()) throw failure('录制工作台尚未就绪。',true,503);
    if (missing.length > maxWindows - windows.size) {
      var error = failure('录制工作台的空余窗位不足。',false,409); error.code='capacity'; throw error;
    }
    missing.forEach(function (id) {
      connect(addWindow(game,{id:id,automatic:automatic === undefined ? planner.spinTarget() > 0 : automatic}));
    });
    reflectControls();
  }
  function focusCaptureGame(gameId, ids) {
    if (!managedPage()) return false;
    var open = Array.from(windows.values()).filter(function (item) {
      return item.game.id === gameId && !item.closingCapture && !item.captureSaved &&
        (!ids || !ids.length || ids.indexOf(item.id) >= 0);
    });
    var target = open.find(function (item) { return item.frame && item.spinTarget > 0 && item.spinCount >= item.spinTarget; }) ||
      open.find(function (item) { return item.frame; }) || open[0];
    if (!target) return false;
    target.heading.tabIndex = -1;
    target.node.scrollIntoView(true);
    return true;
  }
  window.__fpFocusCaptureGame = focusCaptureGame;
  captureCommands = window.createCaptureCommands({
    isId:isId, randomId:randomId, hasGame:function (id) { return catalog.has(id); }, ready:function () { return started && catalog.size > 0; },
    managed:managedPage, limit:function () { return maxWindows; }, update:reflectControls, request:request, launch:launchCaptured,
    claim:function (batchId) { return planner.claim(batchId); }, tell:function (text) { notice.textContent=text; }
  });
  planner = window.createGamePlanner({
    recoverFailedEntries:recoverFailedEntries,
    catalog: catalog, request: request, brandOf: brandOf, isCheck: isCheck,
    managed:managedPage, localCount:function () { return windows.size; },
    focusGame:function (id, ids) {
      if (!managedPage()) return request('/api/capture/workspace','POST',{gameId:id});
      return focusCaptureGame(id, ids) ? Promise.resolve() : Promise.reject(new Error('该游戏的采集窗口已关闭。'));
    },
    setWindowLimits:setWindowLimits,
    refreshControls: reflectControls, remaining: function () { return savingForRestart ? 0 : (managedPage() ? maxWindows - windows.size : maxWindows); },
    spaceFor: function (ids) { return ids.filter(function (id) { return !windows.has(id); }).length <= maxWindows - windows.size; },
    launch:launchCaptured, command:captureCommands.submit, commandBusy:captureCommands.busy,
    pendingCommand:captureCommands.pending
  });
  window.initGameExport(request);
  vendorStatus=window.createVendorStatus(request,function () {
    var chosen=catalog.get(gameSelect.value);
    if (chosen && !isCheck(chosen)) return chosen.id;
    var first=Array.from(catalog.values()).find(function (game) { return !isCheck(game); });
    return first ? first.id : '';
  },randomId);
  initTab();
}());
