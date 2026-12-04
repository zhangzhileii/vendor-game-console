/* 发布使用工作台预设的 GTT 环境，与转换队列独立刷新。 */
window.createGamePublication = function (request) {
  'use strict';
  var picker = document.getElementById('publish-environment');
  var notice = document.getElementById('publication-status');
  var help = document.getElementById('publication-help');
  var environments = [], jobs = [], submitting = new Set(), errors = new Map();
  var reading = null, online = false, timer = null, generation = 0, environmentKey = '';
  var labels = {queued:'发布排队中', running:'正在发布', success:'已发布', failed:'发布失败'};
  function element(tag, text, cls) {
    var n = document.createElement(tag);
    n.textContent = text;
    if (cls) n.className = cls;
    return n;
  }
  function active(job) { return job && (job.status === 'queued' || job.status === 'running'); }
  function latest(list) {
    return list.reduce(function (found, row) { return !found || Number(row.id) > Number(found.id) ? row : found; }, null);
  }
  function renderRow(box) {
    var conversionId = Number(box.dataset.conversionId), environmentId = picker.value;
    var env = environments.find(function (e) { return e.id === environmentId; });
    var relevant = jobs.filter(function (job) { return Number(job.conversionId) === conversionId; });
    var current = latest(relevant.filter(function (job) { return job.environmentId === environmentId; }));
    var shown = current || (!env && latest(relevant)), key = conversionId + '/' + environmentId;
    var pending = submitting.has(key), error = errors.get(key);
    var state = JSON.stringify([env,shown,online,pending,error]);
    if (state === box.dataset.state) return;
    var focused = document.activeElement && box.contains(document.activeElement);
    box.dataset.state = state;
    box.textContent = '';
    if (shown) {
      var target = environments.find(function (e) { return e.id === shown.environmentId; });
      var heading = element('strong',(target ? target.name : shown.environmentId) + ' · ' + (labels[shown.status] || shown.status),'publication-result');
      heading.dataset.phase = shown.status; box.appendChild(heading);
      if (shown.stage) box.appendChild(element('p',shown.stage,'publication-stage'));
      if (shown.message && shown.message !== shown.stage) box.appendChild(element('p',shown.message,'job-message'));
      if (active(shown)) {
        var bar = element('progress',''); bar.max = 100; bar.setAttribute('aria-label','GTT 发布进度');
        if (typeof shown.progress === 'number' && isFinite(shown.progress)) bar.value = Math.max(0,Math.min(100,shown.progress));
        box.appendChild(bar);
      }
      if (shown.status === 'success' && shown.result) {
        var details = [];
        if (shown.result.gameId != null) details.push('GTT 游戏 ID ' + shown.result.gameId);
        if (shown.result.gameCode) details.push(shown.result.gameCode);
        if (details.length) box.appendChild(element('p',details.join(' · '),'job-meta'));
      }
    }
    if (box.dataset.allowed !== 'true') return;
    if (!shown && env && online) box.appendChild(element('span',env.name + ' · 待发布','publication-stage'));
    if (!shown && !env && online && environments.length) box.appendChild(element('span','选择上方的目标环境即可发布。','job-meta'));
    if (error) box.appendChild(element('p',error,'publication-error'));
    if (!env || (current && (active(current) || current.status === 'success'))) return;
    var button = element('button',pending ? '正在提交…' : (current && current.status === 'failed' ? '查看并重试发布' : '核对并发布'),'secondary publish-action');
    button.type = 'button'; button.disabled = !online || pending;
    button.setAttribute('aria-label',button.textContent + ' · ' + env.name + ' · ' + box.dataset.name);
    button.title = '将此成品发布到 ' + env.name;
    button.addEventListener('click', function () {
      if (!window.confirm('将 '+box.dataset.name+' 的成品 #'+conversionId+'（'+box.dataset.digest.slice(0,12)+'）发布到 '+env.name+
        '。此操作会登记并激活版本、发起开放检查。本机环境还包含模拟商户授权。')) return;
      publish(conversionId,environmentId,box.dataset.digest);
    });
    box.appendChild(button);
    if (focused && !button.disabled) button.focus();
  }
  function render() {
    Array.prototype.forEach.call(document.querySelectorAll('.publication-row'),renderRow);
  }
  function accept(data) {
    if (!data || !Array.isArray(data.environments) || !Array.isArray(data.jobs)) throw new Error('发布记录格式无效。');
    online = true; environments = data.environments; jobs = data.jobs;
    var key = JSON.stringify(environments);
    if (key !== environmentKey) {
      environmentKey = key;
      var old = picker.value;
      picker.options.length = 0;
      picker.add(new Option(environments.length ? '选择 GTT 环境' : '尚未配置 GTT 环境',''));
      environments.forEach(function (e) { picker.add(new Option(e.name,e.id)); });
      if (environments.some(function (e) { return e.id === old; })) picker.value = old;
      else if (environments.length === 1) picker.value = environments[0].id;
    }
    picker.disabled = !environments.length;
    notice.textContent = '';
    help.hidden = !!environments.length;
    render();
  }
  function schedule() {
    clearTimeout(timer);
    if (!document.hidden && jobs.some(active)) timer = setTimeout(refresh,1500);
  }
  function refresh() {
    if (reading) return reading;
    var ticket = ++generation;
    reading = request('/api/publication').then(function (data) {
      if (ticket === generation) accept(data);
    }).catch(function (error) {
      if (ticket !== generation) return;
      online = false;
      picker.disabled = true;
      if (!environmentKey) picker.options[0].text = '发布服务暂不可用';
      notice.textContent = '暂时无法读取 GTT 发布状态，请刷新记录重试。' + (error.message || '');
      help.hidden = false;
      render();
    }).then(function () { reading = null; schedule(); });
    return reading;
  }
  function publish(conversionId,environmentId,deliverySha256) {
    var key = conversionId + '/' + environmentId;
    if (submitting.has(key) || !online) return;
    submitting.add(key); errors.delete(key); render();
    ++generation;
    request('/api/publication',{conversionId:conversionId,environmentId:environmentId,deliverySha256:deliverySha256}).then(function () {
      return Promise.resolve(reading).then(refresh);
    }).catch(function (error) {
      errors.set(key,error.message || '无法提交发布任务，请重试。');
    }).then(function () {
      submitting.delete(key); render();
    });
  }
  picker.addEventListener('change',render);
  document.addEventListener('visibilitychange',function () { if (document.hidden) clearTimeout(timer); });
  return {
    refresh:refresh,
    append:function (row, job) {
      var box = element('div','','publication-row');
      box.dataset.conversionId = String(job.id);
      box.dataset.name = job.nameZh || job.nameEn || job.gameId;
      box.dataset.allowed = String(job.canPublish===true);
      box.dataset.digest = job.deliverySha256 || '';
      row.appendChild(box); renderRow(box);
    }
  };
};
