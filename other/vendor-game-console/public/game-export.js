(function () {
  'use strict';
  window.initGameExport=function (request) {
    var endpoint='/api/capture/game-export', panel=document.getElementById('export-panel');
    var toggle=document.getElementById('export-toggle'), start=document.getElementById('export-start');
    var dir=document.getElementById('export-directory'), status=document.getElementById('export-status');
    var timer, version=0;
    function label() { start.textContent=dir.value.trim()?'导出 ZIP':'选择目录并导出'; }
    function render(job) {
      var busy=['choosing','scanning','writing','checking'].indexOf(job.state)>=0;
      start.disabled=dir.disabled=busy;
      var messages={idle:'',choosing:'请在本机窗口选择 ZIP 保存目录。',scanning:'正在清点本机游戏文件…',
        writing:'正在压缩：'+job.files+' / '+job.total+' 个文件',checking:'正在核对原件是否有变化…',
        cancelled:'已取消导出。',done:'已导出 '+job.files+' 个文件：'+job.path,failed:job.message};
      status.textContent=messages[job.state] || '';
      if (busy && !panel.hidden) timer=setTimeout(refresh,1200);
    }
    function refresh() {
      clearTimeout(timer);
      var id=++version;
      request(endpoint,'GET').then(function (job) {
        if (id===version) render(job);
      },function (error) {
        if (id!==version) return;
        status.textContent=error.message+'，正在重新核对导出状态。';
        if (!panel.hidden) timer=setTimeout(refresh,2500);
      });
    }
    toggle.addEventListener('click',function () {
      panel.hidden=!panel.hidden;
      toggle.setAttribute('aria-expanded',String(!panel.hidden));
      if (!panel.hidden) refresh(); else { ++version; clearTimeout(timer); }
    });
    dir.addEventListener('input',label);
    start.addEventListener('click',function () {
      ++version; clearTimeout(timer); start.disabled=dir.disabled=true;
      status.textContent='正在启动导出…';
      request(endpoint,'POST',{destination:dir.value.trim()}).then(function () {refresh();},function (error) {
        status.textContent=error.message;
        start.disabled=dir.disabled=false;
        if (error.status===409 || error.retryable) refresh();
      });
    });
  };
})();
