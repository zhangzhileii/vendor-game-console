(function () {
  'use strict';
  var form=document.getElementById('device-login-form'), field=document.getElementById('account-name');
  var message=document.getElementById('login-message'), button=form.querySelector('button');
  var saved='', ready=false, busy=false;
  try { saved=localStorage.getItem('fp.deviceAccount') || ''; } catch (e) {}
  field.value=saved;
  var pairing=false, code=document.getElementById('pair-code');
  function render(data) {
    pairing=!!data.pairingRequired;
    ready=!!data.ready;
    code.disabled=!pairing; code.required=pairing;
    field.disabled=!ready;
    document.getElementById('pair-step').hidden=!pairing;
    document.getElementById('name-step').hidden=!ready;
    button.textContent=pairing?'验证配对码':'进入工作台';
    button.disabled=!ready && !pairing;
  }
  function pair() {
    if (busy) return;
    busy=true; button.disabled=true;
    fetch('/api/device-pair',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:code.value.trim()})})
      .then(function(res){return res.json().then(function(data){if(!res.ok)throw Error(data.message || '配对失败');});})
      .then(function(){code.value='';location.reload();},function(error){busy=false;button.disabled=false;message.textContent=error.message;});
  }
  function submit(restore) {
    if (busy || !ready || (!restore && !field.value.trim())) return;
    busy=true; button.disabled=true; message.textContent='正在核对设备账号…';
    fetch('/api/device-account',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(restore ? {restore:true} : {name:field.value})}).then(function (res) {
      return res.json().then(function (data) {
        if (!res.ok) throw Error(data.message || '登录失败，请重试。');
        try { localStorage.setItem('fp.deviceAccount',data.name); } catch (e) {}

      });
    }).then(function () { location.reload(); },function (error) {
      busy=false; button.disabled=false; message.textContent=error.message; field.focus();
    });
  }
  function check() {
    if (busy) return;
    fetch('/api/device-account',{credentials:'same-origin',cache:'no-store'}).then(function (res) {
      if (!res.ok) throw Error();
      return res.json();
    }).then(function (data) {
      if (busy) return;
      if (data.signedIn) { location.reload(); return; }
      render(data);
      if (pairing) { if (!message.dataset.pair) message.textContent='请先验证配对码。'; message.dataset.pair='1'; setTimeout(check,2500); return; }
      delete message.dataset.pair;
      if (!ready) { delete button.dataset.ready; message.textContent=data.issue || '等待连接 GTT，连接后会自动重试。'; setTimeout(check,2500); return; }
      if (!button.dataset.ready) { message.textContent=''; button.dataset.ready='1'; }
      if (data.canRestore) submit(true);
      else if (saved && field.value===saved) { saved=''; submit(false); }
      else setTimeout(check,5000);
    },function () { ready=false; button.disabled=true; delete button.dataset.ready; message.textContent='工作台连接中断，正在重试。'; setTimeout(check,2500); });
  }
  form.onsubmit=function (event) { event.preventDefault(); if(pairing) pair(); else submit(); };
  check();
})();
