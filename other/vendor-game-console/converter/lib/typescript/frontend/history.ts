// 本地试玩使用实际 spins 记录。每行对应一个步骤，由持久化的局号归并。
// 游戏引擎当前声明的精度是 100。商户钱包换算由 GTT 公共网关完成。
export function localHistory(records: any[], form: URLSearchParams, summary: boolean, currency: string,
  gid: number, unit: number, render: (event: any, wallet: any) => any) {
  const range = historyRange(form);
  const amount = (n: any) => {
    check(Number.isSafeInteger(n) && n >= 0, "HISTORY_AMOUNT_INVALID");
    return BigInt(n);
  };
  const id = (value: any) => {
    check((typeof value === "string" && value.length > 0) || Number.isSafeInteger(value), "HISTORY_ID_INVALID");
    return String(value);
  };
  const totals = (debit: bigint, credit: bigint) => ({
    bet: money(debit, unit), win: money(credit, unit), profit: money(credit - debit, unit)
  });
  const groups = new Map<string, any>();
  for (const row of records) {
    const r = JSON.parse(row.response_json), e = r.outcome, w = r.wallet;
    const rid = id(row.round_id), time = Number(row.created_at) * 1000;
    check(rid === id(r.round_id) && rid === id(e.round_id) && Number.isSafeInteger(time), "HISTORY_ROUND_INVALID");
    const debit = amount(w.debit_minor), credit = amount(w.credit_minor);
    const before = amount(w.before_minor), after = amount(w.after_minor);
    check(before - debit + credit === after, "HISTORY_RECEIPT_MISMATCH");
    if (!groups.has(rid)) groups.set(rid, {id:rid, time, steps:[], debit:BigInt(0), credit:BigInt(0)});
    const g = groups.get(rid);
    g.debit += debit;
    g.credit += credit;
    g.status = e.si?.nst === 1 ? "completed" : "active";
    g.steps.push({id:id(e.sid), operation:id(row.id), time, status:"settled", ...totals(debit, credit),
      before:money(before,unit), afterBet:money(before-debit,unit), after:money(after,unit),
      debitId:null, creditId:null, event:e, wallet:w});
  }
  const all = [...groups.values()].reverse().filter(g => g.time >= range.start && g.time <= range.end);
  const offset = (range.page - 1) * range.size;
  return pgHistory({
    currency, count:all.length, latest:all[0]?.id ?? "", updated:all[0]?.time ?? null,
    ...totals(all.reduce((n,g)=>n+g.debit,BigInt(0)),all.reduce((n,g)=>n+g.credit,BigInt(0))),
    rounds:summary ? [] : all.slice(offset,offset+range.size).map(g=>({...g,...totals(g.debit,g.credit)}))
  },gid,summary,render);
}
