(function () {
  'use strict';
  window.gameAcceptance = function (checks) {
    checks = checks || {};
    var local = checks.local_playable === 'passed' ? '通过' :
      checks.typescript === 'passed' && checks.service === 'passed' ? '计奖和本地接口已通过，原版界面待验证' : '待验证';
    var full = checks.full_verification === 'passed' ? '通过' : [
      checks.all_features === 'passed' ? '玩法已逐项核实' : '玩法覆盖待核实',
      checks.source_wallet === 'failed' ? '原站钱包有差异' : checks.source_wallet === 'passed' ? '本批原站钱包逐步吻合' : '原站钱包待核实'
    ].join('，');
    var lines = ['原版客户端可玩、已支持玩法计奖 · ' + local, '全部玩法及原站钱包 · ' + full];
    if (checks.rule_boards) {
      lines.push('按规则生成的特殊派彩 · 指定盘面' + (checks.rule_boards === 'passed' ? '验算通过' : '待验算') +
        '，本批原站' + (checks.rule_observed === 'passed' ? '已抓到对应回合' : '尚缺对应回合'));
    }
    if (checks.local_fixture === 'passed') lines.push('可用已验算的闭合回合做本地结算联调，入口见失败报告。');
    lines.push(checks.history === 'passed' ? 'History · 通过' :
      checks.history === 'failed' ? 'History · 未通过，见逐局报告' :
      checks.history === 'skipped' ? 'History · 已跳过' : 'History · 待核对');
    return lines;
  };
}());
