/* 普通页只投递开窗意图，受管页内按同一指令编号创建一次窗格。 */
window.createCaptureCommands = function (workspace) {
  'use strict';
  var operations = Object.create(null), serial = Promise.resolve(), busy = false, executing = 0;
  var memory = Object.create(null);
  function read(key) {
    try { return JSON.parse(sessionStorage.getItem(key)) || memory[key]; } catch (_) { return memory[key]; }
  }
  function write(key, value) {
    memory[key] = value;
    try { if (value) sessionStorage.setItem(key,JSON.stringify(value)); else sessionStorage.removeItem(key); } catch (_) {}
  }
  function issue(code,message) { var err = new Error(message); err.code = code; return err; }
  function verify(cmd) {
    if (!cmd || !workspace.isId(cmd.operationId)) throw issue('invalid','指令编号无效。');
    if (cmd.action === 'next' && workspace.isId(cmd.batchId)) return 'next:'+cmd.batchId;
    if (cmd.action === 'open' && /^tes-/.test(cmd.gameId) && workspace.hasGame(cmd.gameId) &&
        Number.isSafeInteger(cmd.quantity) && cmd.quantity >= 1) return 'open:'+cmd.gameId+':'+cmd.quantity;
    throw issue('invalid','游戏、窗数或队列批次无效。');
  }
  function windowIds(cmd) {
    var ids = [];
    for (var i = 0; i < cmd.quantity; i++) {
      var label = 'fp-open:'+cmd.operationId+':'+i;
      var bytes = new Uint8Array(label.length);
      for (var j = 0; j < label.length; j++) bytes[j] = label.charCodeAt(j);
      ids.push(crypto.subtle.digest('SHA-256',bytes).then(function (hash) {
        return Array.prototype.map.call(new Uint8Array(hash,0,16),function (b) { return ('0'+b.toString(16)).slice(-2); }).join('');
      }));
    }
    return Promise.all(ids);
  }
  function execute(cmd) {
    var signature;
    try { signature = verify(cmd); } catch (error) { return Promise.resolve({ok:false,code:'invalid',message:error.message}); }
    if (!workspace.managed()) return Promise.resolve({ok:false,code:'unavailable',message:'当前页面未绑定本地录制器。'});
    var key = 'vendor-workspace.capture-result.'+cmd.operationId, saved = read(key), running = operations[cmd.operationId];
    if ((saved || running) && (saved || running).signature !== signature)
      return Promise.resolve({ok:false,code:'conflict',message:'同一指令编号已有其他操作。'});
    if (saved) return Promise.resolve(saved.result);
    if (running) return running.promise;
    executing++;
    workspace.update();
    var task = serial.then(function () {
      if (cmd.action === 'next') return workspace.claim(cmd.batchId);
      if (cmd.quantity > workspace.limit()) throw issue('capacity','本次直接开窗超过最大窗口数，可加入队列分批执行。');
      return windowIds(cmd).then(function (ids) { workspace.launch(cmd.gameId,ids); return {gameId:cmd.gameId,windowIds:ids}; });
    }).then(function (batch) {
      var result = {ok:true,operationId:cmd.operationId,gameId:batch.gameId,quantity:batch.windowIds.length,windowIds:batch.windowIds};
      write(key,{signature:signature,result:result});
      return result;
    }).catch(function (error) {
      return {ok:false,code:error.code || (error.status === 409 ? 'conflict' : 'unavailable'),message:error.message};
    }).then(function (result) {
      delete operations[cmd.operationId];
      executing--;
      workspace.update();
      return result;
    });
    operations[cmd.operationId] = {signature:signature,promise:task};
    serial = task;
    return task;
  }
  function submit(intent, stableId) {
    if (busy || executing) return Promise.resolve(false);
    busy = true;
    workspace.update();
    var signature = JSON.stringify(intent), pendingKey = 'vendor-workspace.pending-capture.'+signature;
    var before = read(pendingKey);
    var cmd = !stableId && before && before.signature === signature ? before.command :
      Object.assign({operationId:stableId || workspace.randomId()},intent);
    write(pendingKey,{signature:signature,command:cmd});
    var local = workspace.managed();
    workspace.tell(local ? '正在创建采集窗口…' : '正在打开录制工作台…');
    var dispatch = local ? execute(cmd) : workspace.request('/api/capture/open','POST',cmd);
    return dispatch.then(function (result) {
      if (!result || !result.ok) throw issue(result && result.code || 'unavailable',result && result.message || '录制器尚未确认。');
      write(pendingKey,null);
      workspace.tell(local ? '' : '已在录制工作台打开 '+result.quantity+' 个游戏窗口，可在那里继续操作。');
      return true;
    }).catch(function (error) {
      workspace.tell(error.message);
      return false;
    }).then(function (confirmed) { busy=false; workspace.update(); return confirmed; });
  }
  return {submit:submit,busy:function () { return busy || executing > 0; },
    pending:function (intent) { return !!read('vendor-workspace.pending-capture.'+JSON.stringify(intent)); }, expose:function () {
    if (workspace.managed() && workspace.ready()) window.__fpOpenCaptureCommand=execute;
  }};
};
