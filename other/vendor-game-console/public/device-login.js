(function () {
  'use strict';
  var form=document.getElementById('device-login-form'), field=document.getElementById('account-name');
  var message=document.getElementById('login-message'), button=form.querySelector('button');
  var ready=false, busy=false, redeemed='';
  var pairing=false, code=document.getElementById('pair-code');
  var progress=document.getElementById('pair-progress'), pollTimer, pollVersion=0;
  function scheduleCheck(delay) {
    clearTimeout(pollTimer);
    pollTimer=setTimeout(check,delay);
  }
  function render(data) {
    pairing=!!data.pairingRequired;
    ready=!!data.ready;
    code.disabled=!pairing; code.required=pairing;
    field.disabled=!ready;
    document.getElementById('pair-step').hidden=!pairing;
    document.getElementById('name-step').hidden=!ready;
    button.textContent=pairing?'验证配对码':'确认名称并进入工作台';
    button.disabled=!ready && !pairing;
  }
  function pair() {
    if (busy) return;
    busy=true;
    clearTimeout(pollTimer);
    pollVersion++;
    code.readOnly=true;
    button.disabled=true;
    progress.hidden=false;
    message.textContent='正在验证配对码，请稍候…';
    fetch('/api/device-pair',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:code.value.trim()})})
      .then(function(res){return res.json().then(function(data){if(!res.ok)throw Error(data.message || '配对失败');});})
      .then(function(){
        redeemed=code.value.trim(); code.value=''; code.readOnly=false;
        field.value=''; busy=false; progress.hidden=true;
        render({}); message.textContent='配对成功，正在读取设备信息…'; check();
      },function(error){
        busy=false; progress.hidden=true; code.readOnly=false; button.disabled=false;
        message.textContent=error.message; code.focus(); scheduleCheck(2500);
      });
  }
  function submit(restore) {
    if (busy || !ready || (!restore && !field.value.trim())) return;
    if (!restore && redeemed && field.value.trim().toLowerCase()===redeemed.toLowerCase()) {
      message.textContent='这里请填写你给电脑起的名称，例如「采集机-02」。'; field.focus(); return;
    }
    busy=true; button.disabled=true; message.textContent='正在核对设备账号…';
    fetch('/api/device-account',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(restore ? {restore:true} : {name:field.value})}).then(function (res) {
      return res.json().then(function (data) {
        if (!res.ok) throw Error(data.message || '登录失败，请重试。');
      });
    }).then(function () { location.reload(); },function (error) {
      busy=false; button.disabled=false; message.textContent=error.message; field.focus();
    });
  }
  function check() {
    if (busy) return;
    var version=pollVersion;
    fetch('/api/device-account',{credentials:'same-origin',cache:'no-store'}).then(function (res) {
      if (!res.ok) throw Error();
      return res.json();
    }).then(function (data) {
      if (busy || version!==pollVersion) return;
      if (data.signedIn) { location.reload(); return; }
      render(data);
      if (pairing) { if (!message.dataset.pair) message.textContent='请先验证配对码。'; message.dataset.pair='1'; scheduleCheck(2500); return; }
      delete message.dataset.pair;
      if (!ready) { delete button.dataset.ready; message.textContent=data.issue || '等待连接 GTT，连接后会自动重试。'; scheduleCheck(2500); return; }
      if (!button.dataset.ready) {
        message.textContent=redeemed?'配对成功，请填写设备名称。':''; button.dataset.ready='1';
        if (!data.canRestore) field.focus();
      }
      if (data.canRestore) submit(true);
      else scheduleCheck(5000);
    },function () {
      if (busy || version!==pollVersion) return;
      ready=false; button.disabled=true; delete button.dataset.ready; delete message.dataset.pair;
      message.textContent='工作台连接中断，正在重试。'; scheduleCheck(2500);
    });
  }
  form.onsubmit=function (event) { event.preventDefault(); if(pairing) pair(); else submit(); };
  check();
})();
