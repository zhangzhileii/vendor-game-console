import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import * as p from "../../../../other/shared/compat/runtime.js";
import { check, encode, ServiceError } from "../../../../other/shared/core.js";
import { generateRound, toMinor, validateRules, boardSize, type Bet, type PgStep, type Rules } from "./reel_ways.js";
import * as rulesModule from "./reel_ways.js";

type Counters = Record<string,number>;
const withCounters = rulesModule as unknown as {
  carryContext?:(rules:Rules, previous:PgStep|null)=>Counters;
  generateRound:(rules:Rules, seed:string, bet:Bet, counters:Counters)=>PgStep[];
};

export interface GameConfig extends Rules {
  game_id: string;
  title: string;
  version: string;
  initial_board: number[];
  initial_bet?: Bet;
}

type PlayerBet = Bet & {player_choice?: number};
const selectable = rulesModule as unknown as {
  nextDuel?: (c:Rules,seed:string,bet:Bet,index:number,previous:PgStep,choice?:number)=>PgStep;
  generateSelectedRound?: (c:Rules,seed:string,bet:Bet,choice?:{player_choice:number,auto_selection:boolean})=>PgStep[];
};
function normalizeBet(config: GameConfig, raw: unknown): PlayerBet {
  const value = p.plain(raw);
  check(value && typeof value === "object" && !Array.isArray(value), "BET_INVALID");
  check(Object.keys(value).every(key => (["coin_minor","level","cs","ml"].includes(key) || ((!!selectable.generateSelectedRound || !!(config as any).duel) && key==="player_choice"))),
    "FEATURE_UNSUPPORTED", "未核验的购买或额外下注无法结算。");
  check(!(Object.hasOwn(value,"coin_minor") && Object.hasOwn(value,"cs")) &&
    !(Object.hasOwn(value,"level") && Object.hasOwn(value,"ml")), "BET_INVALID");
  if (Object.hasOwn(value,"cs")) check(typeof value.cs === "number" && config.coins.includes(value.cs), "BET_INVALID");
  const coin_minor = Object.hasOwn(value,"cs") ? toMinor(value.cs) :
    value.coin_minor ?? config.initial_bet?.coin_minor ?? toMinor(config.coins[0]);
  const level = value.level ?? value.ml ?? config.initial_bet?.level ?? config.levels[0];
  check(Number.isSafeInteger(coin_minor) && config.coins.includes(coin_minor / 100) &&
    Number.isSafeInteger(level) && config.levels.includes(level), "BET_INVALID");
  if (Object.hasOwn(value,"player_choice")) {
    check(Number.isInteger(value.player_choice) && ((config as any).duel
      ? [101,102,103].includes(value.player_choice)
      : !!selectable.generateSelectedRound && value.player_choice>=2 && value.player_choice<=6),"CHOICE_INVALID");
    return {coin_minor,level,player_choice:value.player_choice};
  }
  return {coin_minor,level};
}

export function createCapturedEngine(config: GameConfig) {
  check(config.game_id === "__GAME_CODE__" && typeof config.version === "string" && config.version.length &&
    typeof config.title === "string" && config.title.length, "CONFIG_INVALID");
  try { validateRules(config); }
  catch (error) { throw new ServiceError("CONFIG_INVALID", (error as Error).message); }
  check(Array.isArray(config.initial_board) && config.initial_board.length === boardSize(config) &&
    config.initial_board.every(Number.isSafeInteger), "CONFIG_INVALID", "缺少原版 GameInfo 的初始盘面。");
  const defaultBet = normalizeBet(config,config.initial_bet ?? {});
  const ruleset = createHash("sha256").update(encode(config)).digest("hex").slice(0,16);
  const engine: any = {
    game_id:config.game_id, title:config.title, version:config.version, minor_unit:100, ruleset_id:ruleset, config:p.from(config),
  };
  engine.normalize_bet = p.native(([value]) => p.from(normalizeBet(config,value)));
  engine.initial_state = p.native(() => p.from({
    phase:"ready", sid:"0", round_id:"0", step:0, ruleset_id:ruleset, board:[...config.initial_board],
    bet:defaultBet, last_event:null,
  }));
  engine.public_state = p.native(([raw]) => {
    const state = {...p.plain(raw)};
    delete state.round_seed;
    delete state.round_counters;
    return p.from(state);
  });
  engine.step = p.native(([rawState, rawBet, seed, sid]) => {
    const state = p.plain(rawState), input = normalizeBet(config,rawBet);
    const bet:Bet={coin_minor:input.coin_minor,level:input.level};
    check(state && state.ruleset_id === ruleset && (state.phase === "ready" || state.phase === "continue") &&
      typeof seed === "string" && seed.length && typeof sid === "string" && sid.length, "STATE_INVALID");
    const opening = state.phase === "ready";
    if (!opening) {
      check(state.bet?.coin_minor === bet.coin_minor && state.bet?.level === bet.level,
        "BET_INVALID", "连续掉落和免费回合沿用本局下注。");
      check(typeof state.round_seed === "string" && state.round_seed.length &&
        typeof state.round_id === "string" && state.round_id.length && Number.isInteger(state.step) && state.step >= 0,
        "STATE_INVALID");
    }
    const roundSeed = opening ? seed : state.round_seed;
    const index = opening ? 0 : state.step + 1;
    // 少数原版展示计数跨付费局累积。重算已开始的局时仍采用开局时的计数。
    const duel=!!(config as any).duel && !!selectable.nextDuel;
    const amount=String(bet.coin_minor*bet.level*config.base_bet);
    const prior=duel ? state.stake_events?.[amount] : state.last_event;
    const counters = withCounters.carryContext
      ? (opening ? withCounters.carryContext(config,prior?.si ?? null) : state.round_counters)
      : null;
    if (withCounters.carryContext) check(counters && typeof counters === "object" &&
      Object.values(counters).every(v=>Number.isSafeInteger(v) && Number(v)>=0),"STATE_INVALID");
    let choice=state.round_choice;
    if (selectable.generateSelectedRound) {
      const awaiting=!opening && state.last_event?.si?.nst===31;
      check(awaiting===(input.player_choice!==undefined),"CHOICE_INVALID","本局动作与当前选人阶段不符。");
      if(awaiting) choice=input.player_choice;
    }
    if(duel){
      const awaiting=!opening && [31,32].includes(state.last_event?.si?.nst);
      check(awaiting===(input.player_choice!==undefined),"CHOICE_INVALID","请按原版阶段选择出拳或旋转。");
    }
    let si: PgStep;
    // 出拳依赖玩家当次选择，按已保存步骤逐次结算。其他玩法按原有种子重建整局。
    try {
      if(duel&&!opening) si=selectable.nextDuel!(config,roundSeed,bet,index,state.last_event.si,input.player_choice);
      else si=(selectable.generateSelectedRound
      ? selectable.generateSelectedRound(config,roundSeed,bet,choice ? {player_choice:choice,auto_selection:false} : undefined)
      : counters ? withCounters.generateRound(config,roundSeed,bet,counters) : generateRound(config,roundSeed,bet))[index]; }
    catch (error) { throw new ServiceError("RULE_EVIDENCE_GAP",(error as Error).message,409); }
    check(si && (opening || state.last_event?.si?.nst === si.st), "STATE_INVALID");
    const roundId = opening ? sid : state.round_id;
    const nextPhase = si.nst === 1 ? "ready" : "continue";
    const debit = toMinor(si.tb), credit = toMinor(si.tw);
    const event = {
      sid, round_id:roundId, step:index, phase:state.phase, next_phase:nextPhase, bet, board:si.rl,
      debit_minor:debit, base_bet_minor:bet.coin_minor*bet.level*config.base_bet, win_minor:credit,
      round_award_minor:toMinor(si.aw), free:si.fs ?? null, ruleset_id:ruleset, si,
    };
    const next = {
      phase:nextPhase, sid, round_id:roundId, step:index, ruleset_id:ruleset, board:si.rl, bet, last_event:event,
      ...(duel ? {stake_events:{...state.stake_events,[amount]:event},view_bet:bet} : {}),
      ...(nextPhase === "continue" ? {round_seed:roundSeed, ...(choice ? {round_choice:choice} : {}), ...(counters ? {round_counters:counters} : {})} : {}),
    };
    return {state:p.from(next),event:p.from(event),debit_minor:debit,credit_minor:credit};
  });
  return engine;
}

export const GameEngine = p.native(([configuration]) => {
  const source = configuration ?? p.sourcePath("services/__GAME_CODE__/config/__GAME_CODE__.json");
  const config = typeof source === "string" ? JSON.parse(readFileSync(source,"utf8")) : p.plain(source);
  return createCapturedEngine(config);
});
export { GameEngine as CapturedGame };
