/** 从失败报告中选择已独立验算的完整样本，联调同局扣注及逐步派彩。 */
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

type VerifiedStep = { row: number; board_sha256: string; stake: number; award: number };
type Fixture = { mode: string; rounds: { round: number; steps: VerifiedStep[] }[] };

function units(value: string | number) {
  const parts = /^(0|[1-9]\d*)(?:\.(\d{1,4}))?$/.exec(String(value));
  if (!parts) throw Error('金额须为非负数，最多四位小数');
  const amount = Number(parts[1] + (parts[2] || '').padEnd(4, '0'));
  if (!Number.isSafeInteger(amount)) throw Error('金额超出本地联调范围');
  return amount;
}

export function settle(fixture: Fixture, round: number, opening: string) {
  const item = fixture?.mode === 'verified-captured-rounds' && fixture.rounds.find(r => r.round === round);
  if (!item || !item.steps.length) throw Error('本报告没有这个已验算的闭合回合');
  let balance = units(opening);
  const entries = item.steps.map((s, index) => {
    const debit = units(s.stake), credit = units(s.award);
    if ((index === 0) !== (debit > 0) || !/^[0-9a-f]{64}$/.test(s.board_sha256)) throw Error('样本的扣注顺序或盘面摘要无效');
    if (balance < debit) throw Error('模拟期初余额不足');
    balance = balance - debit + credit;
    if (!Number.isSafeInteger(balance)) throw Error('余额超出本地联调范围');
    return { sourceRow:s.row, debitUnits:debit, awardUnits:credit, balanceUnits:balance };
  });
  return { round, unitsPerCoin:10000, openingUnits:units(opening), closingUnits:balance, entries };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const [, , path, round, opening] = process.argv;
    if (!path || !/^[1-9]\d*$/.test(round) || opening === undefined) throw Error('用法：node converter/local-settlement.ts <失败报告> <回合编号> <模拟期初余额>');
    const report = JSON.parse(readFileSync(path, 'utf8'));
    console.log(JSON.stringify(settle(report.local_fixture, Number(round), opening), null, 2));
  } catch (error) {
    console.error(error instanceof Error ? error.message : '本地样本结算失败');
    process.exitCode = 1;
  }
}
