// 输入为转换器已脱敏的同版规则及原始步骤；执行的是即将交付的 TypeScript 规则。
import { readFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { createHash } from "node:crypto";
import { registerHooks } from "node:module";

const fromInput = process.argv.includes("--stdin");
const base = new URL(fromInput ? "./" : "../engine/", import.meta.url);
const readJSON = path => JSON.parse(readFileSync(new URL(path, import.meta.url), "utf8"));
async function inputs() {
  if (fromInput) return JSON.parse(readFileSync(0, "utf8"));
  const { id } = readJSON("../../instance/service.json");
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(id)) throw Error("无效的工程编号");
  const model=readJSON("../../instance/config/" + id + ".json");
  // 历史测试只提供原始样本和留出分界。模型与代码始终使用当前待交付版本。
  if (process.argv.includes("--regression")) {
    const {steps,split,lineOnly}=JSON.parse(readFileSync(0,"utf8"));
    return {model,steps,split,lineOnly};
  }
  return {model,steps:(await import("./normal_spins.ts")).normalSpins,
    split:readJSON("../../docs/逐局验收.json").training_steps};
}
const { model, steps, split, lineOnly } = await inputs();
const registry = readJSON("./engine-registry.json");
if (!/^[a-z][a-z0-9_]*$/.test(model.implementation) ||
    !Object.hasOwn(registry, model.implementation) ||
    (model.family && registry[model.implementation].family !== model.family))
  throw new Error("规则尚未注册 TypeScript 引擎或机制不匹配");
// 源模板使用项目编译后 .js 路径。离线验收只为模板自身的相对引用解析同名 TypeScript。
registerHooks({resolve(spec,ctx,next) {
  if (/^\.\/[a-z][a-z0-9_]*\.js$/.test(spec) && ctx.parentURL?.startsWith(base.href))
    return next(spec.slice(0,-3)+".ts",ctx);
  return next(spec,ctx);
}});
const {calculateCaptured,generateRound,toMinor,validateRules,carryContext,validateCapturedRounds,checkedFields,verifyLineBoards,awards} = await import(new URL(model.implementation + ".ts", base).href);
validateRules(model);
if (!Array.isArray(steps) || !Number.isInteger(split) || split < 1 || split >= steps.length)
  throw new Error("缺少独立的原版回合留出集");
// 早期固定线报告只核过线奖，没有出拳输入。重验相同字段，不能据此宣称旧样本覆盖了新增玩法。
if (lineOnly && (!process.argv.includes("--regression") || model.implementation!=="fixed_grid"
    || typeof awards!=="function" || steps.some(s=>"_battle" in s || "sf" in s)))
  throw Error("历史线奖样本范围与当前引擎不匹配");
validateCapturedRounds?.(steps,split);
// 金框位置的返回顺序随掉落变化。保留重复格、移动方向以及与赔付逐项对应的中奖组顺序。
function comparable(key,value) {
  // 澳门同一版有两种免费局编码。只兼容成对出现且均为数字零的保留位。
  if (model.implementation==="dreams_macau" && key==="fs" && value?.cmbv===0 && value?.pmbv===0) {
    const {cmbv,pmbv,...rest}=value;
    return rest;
  }
  if (["leprechaun_riches","anubis_wrath","mahjong_ways"].includes(model.implementation) && key === "ptbr" && Array.isArray(value)) return [...value].sort((a,b)=>a-b);
  if (model.implementation !== "symbol_touch" || value == null) return value;
  const positions = cells => [...cells].sort((a,b)=>a-b);
  if (["gsp","ngsp","wgsp","wpl","ptbr"].includes(key)) return positions(value);
  if (key === "cwsp") return value.map(positions).sort((a,b)=>a[0]-b[0]);
  if (key === "cgsp" || key === "gpps") return [...value].sort((a,b)=>a[0]-b[0]);
  if (key === "wp") return Object.fromEntries(Object.entries(value).map(([symbol,groups])=>[symbol,groups.map(positions)]));
  return value;
}
let previous = null;
let roundContext;
const starts = new Set(), mismatches = [];
const audit = process.argv.includes("--capture-audit") ? [] : null;
for (const [i, capture] of steps.entries()) {
  if (capture.st === 1) {
    roundContext = carryContext?.(model,previous);
    previous = null;
    starts.add(JSON.stringify(capture.rl));
  }
  const bet = {coin_minor:toMinor(capture.cs),level:capture.ml};
  const step = lineOnly ? awards(model,capture.rl,bet) : calculateCaptured(model,previous,capture,bet,roundContext);
  const differing = new Set();
  if (checkedFields && checkedFields.some(key=>!(key in step) || !(key in capture))) throw Error("普通线奖缺少对比字段");
  for (const key of Object.keys(step)) {
    if (!isDeepStrictEqual(comparable(key,step[key]),comparable(key,capture[key] ?? null))) differing.add(key);
  }
  for (const key of Object.keys(capture)) {
    if (checkedFields && ["st","nst","rl","cs","ml"].includes(key)) continue;
    if (!(key in step) && key !== "_battle" && key !== "_wallet_ok" && key !== "_same_parent" && capture[key] !== null) differing.add(key);
  }
  if (differing.size) mismatches.push({step:i+1, fields:[...differing]});
  if (audit) {
    const result={payout:step.tw,differences:[...differing]};
    if (differing.has("gwt") && Number.isInteger(capture.gwt) && Number.isInteger(step.gwt))
      result.win_tier={captured:capture.gwt,calculated:step.gwt,state:capture.st,next:capture.nst};
    audit.push(result);
  }
  previous = step;
}
const bet = {coin_minor:toMinor(model.coins[0]),level:model.levels[0]};
if (audit) {
  console.log(JSON.stringify(audit));
  process.exit(0);
}
const examples = {}, failures = {};
let fresh = 0;
for (let index = 0; index < 512; index++) {
  const seed = String(index).padStart(32,"0");
  let round;
  try { round = generateRound(model,seed,bet); }
  catch (error) {
    failures[error.message] = (failures[error.message] ?? 0) + 1;
    continue;
  }
  if(model.duel && round[0].nst!==1){
    const {nextDuel}=await import(new URL("fixed_grid.ts",base).href);
    while(round.at(-1).nst!==1 && round.length<128){
      const s=round.at(-1);
      round.push(nextDuel(model,seed,bet,round.length,s,[31,32].includes(s.nst)?101:undefined));
    }
  }
  if (round.at(-1).nst !== 1 || round.slice(1).some(step => step.tb !== 0)) throw Error("新局未闭合或重复扣注");
  if (!starts.has(JSON.stringify(round[0].rl))) fresh++;
  const paid = round.reduce((sum,step) => sum + toMinor(step.tw),0);
  const bonus = model.family === "fortune-ox-ten-lines" ? "respin" : "free";
  const hasBonus = round.some(step => step.fs || (["emperors_favour","hallow_win"].includes(model.implementation) && step.st === 3));
  const kind = hasBonus ? bonus : paid ? "winning" : "losing";
  if (!examples[kind]) {
    if (!isDeepStrictEqual(model.duel?round.slice(0,1):round,generateRound(model,seed,bet))) throw Error("相同种子重算不一致");
    examples[kind] = {seed,steps:round.length,stake_minor:toMinor(round[0].tb),payout_minor:paid,
      hash:createHash("sha256").update(JSON.stringify(round)).digest("hex")};
  }
}
const passed = !mismatches.length && fresh > 0 && Boolean(examples.winning && examples.losing);
const battle=model.duel && !lineOnly ? await (await import("./verify-battle.mjs")).verifyBattle(base,model,steps) : undefined;
console.log(JSON.stringify({passed,battle,rule_boards:verifyLineBoards?.(model,bet),checked_fields:checkedFields,compared:steps.length,holdout:steps.length-split,mismatches,
  fresh_boards:fresh,seeds:512,examples,rule_gaps:failures}));
if (!passed) process.exitCode = 1;
