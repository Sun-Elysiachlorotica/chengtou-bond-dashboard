// 在本地隔离上下文中执行实际离线看板的指标与日历函数。
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const html = fs.readFileSync("城投债看板.html", "utf8");
const code = html.slice(html.lastIndexOf("const D = "), html.lastIndexOf("/* --- 交互 --- */"));
const context = {document: {querySelector: () => ({})}, privateFlag: process.argv[2] === "1", tier:Number(process.argv[3]||3), expanded:process.argv[4]==="1"};
const result = vm.runInNewContext(code + `
if(S.tier!==4) throw Error("默认应为地方国企");
if (!S.priv) throw Error("默认应包含私募");
S.priv = privateFlag;
S.tier = tier;
if (expanded) { S.ppn = S.finance = true; S.basis = "p"; }
S.range = 12;
const list = rows();
const calendar = renderCalendar(list).totals.reduce((s,x) => s+x, 0);
({...metrics(list), fiscal:pressureRows(list), calendar, leap: addMonths(20240229, 12)})
`, context, {timeout: 10000});
assert.equal(result.leap, 20250228);
assert.ok(Math.abs(result.f12 - result.calendar) < 0.0001);
console.log(JSON.stringify(result));
