(function () {
  var id = location.hash.slice(1);
  if (!/^[a-f0-9]{32}$/.test(id)) return;
  document.getElementById('session').textContent = id;
  function send(kind) { parent.postMessage({type: 'vendor-console:' + kind}, location.origin); }
  document.getElementById('disconnect').onclick = function () { send('disconnected'); };
  send('ready');
}());
