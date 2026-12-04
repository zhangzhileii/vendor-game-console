import { check } from "./core.js";

// 商户网关与转换成品共用协议和整数换算。各自只从本环境读取已保存记录。
export type HistoryResult = {
  unverified?:boolean; adjustment?:number; reconciled?:boolean; receiptCount?:number;
  currency: string; count: number; latest: string; updated: number | null;
  bet: number; win: number; profit: number;
  rounds: { id: string; time: number; status: string; bet: number; win: number;
    profit: number; unverified?:boolean; adjustment?:number; reconciled?:boolean; receipts?:any[]; steps: any[] }[];
};
export function historyRange(form: URLSearchParams) {
  const integer = (name: string, fallback: number) => {
    const v = form.get(name);
    if (v === null || v === "") return fallback;
    check(
      form.getAll(name).length === 1 &&
        /^\d+$/.test(v) &&
        Number.isSafeInteger(Number(v)),
      "HISTORY_RANGE_INVALID",
    );
    return Number(v);
  };
  const start = integer("dtf", 0),
    end = integer("dtt", 253402300799999),
    page = integer("bn", 1),
    size = integer("rc", 15);
  check(
    start <= end &&
      end <= 253402300799999 &&
      page >= 1 &&
      size >= 1 &&
      size <= 100 &&
      Number.isSafeInteger((page - 1) * size),
    "HISTORY_RANGE_INVALID",
  );
  return { start, end, page, size };
}

export function money(value: bigint, unit: number) {
  check([100, 10000].includes(unit), "HISTORY_UNIT_INVALID");
  const n = Number(value) / unit;
  check(
    Number.isSafeInteger(Number(value)) &&
      BigInt(Math.round(n * unit)) === value,
    "HISTORY_AMOUNT_INVALID",
  );
  return n;
}

export function pgHistory(
  data: HistoryResult,
  gid: number,
  summary: boolean,
  render: (e: any, w: any) => any,
) {
  if (summary)
    return {
      bs: {
        gid,
        bc: data.count,
        btba: data.bet,
        btwa: data.win,
        ...(data.unverified?{adjustment:null,unverified:true}:{}),
        ...(data.reconciled?{adjustment:data.adjustment,receipt_count:data.receiptCount}:{}),
        btwla: data.profit,
        lbid: data.latest,
      },
      lut: data.updated,
    };
  return {
    bh: data.rounds.map((g) => {
      const bd = g.steps.map((s: any) => {
        const tx = s.event ? render(s.event, s.wallet) : null;
        const gd = tx
          ? {
              ...tx,
              sid: s.id,
              psid: g.id,
              tst: g.time,
              tb: s.bet,
              tw: s.win,
              np: s.profit,
              blb: s.before,
              blab: s.afterBet,
              bl: s.after,
              wlb: s.after,
            }
          : null;
        return {
          tid: s.id,
          bt: s.time,
          bl: s.after,
          tba: s.bet,
          twla: s.profit,
          ib: false,
          gd,
          operation_id: s.operation,
          status: s.status,
          win: s.win,
          balance_before: s.before,
          balance_after_bet: s.afterBet,
          balance_after: s.after,
          debit_transaction_id: s.debitId,
          credit_transaction_id: s.creditId,
        };
      });
      const free = bd.filter((b: any) => b.gd?.fs);
      return {
        gid,
        cc: data.currency,
        tid: g.id,
        bt: g.time,
        gtba: g.bet,
        gtwa: g.win,
        ...(g.unverified?{adjustment:null,unverified:true}:{}),
        ...(g.reconciled?{adjustment:g.adjustment,receipts:g.receipts}:{}),
        gtwla: g.profit,
        ge: (free[0] ?? bd[0]).gd?.ge ?? [],
        fscc: free.filter((b: any) => b.gd.st === 21).length,
        mgcc: bd.filter((b: any) => b.gd?.mg).length,
        status: g.status,
        bd,
      };
    }),
  };
}
