// Runs the phone UI's own script against a fake DOM.
//
// The board reports `mode` as "TIMER"/"CLOCK" (MODE_NAMES) while the UI keys its
// tabs "timer"/"clock", so comparing the two directly made the colour vanish one
// poll after the tap — exactly the "กดแล้วสีไม่ค้าง" K reported on 2026-12-03.
// This harness pins the fix by driving the real script, not a copy of it.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const src = readFileSync(new URL("./webui.h", import.meta.url), "utf8");
const html = src.split('R"HTML(')[1].split(')HTML"')[0];
const js = html.match(/<script>\n(const MODES[\s\S]*?)<\/script>/)[1];

function element(id) {
  const el = {
    id, className: "", dataset: {}, children: [], textContent: "", value: "", style: {},
    appendChild(child) { this.children.push(child); },
  };
  Object.defineProperty(el, "innerHTML", {
    get() { return el._html || ""; },
    set(v) { el._html = v; if (v === "") el.children = []; },
  });
  return el;
}

async function run(uiState) {
  const nodes = {};
  const document = {
    getElementById: (id) => (nodes[id] ||= element(id)),
    createElement: (tag) => element(tag),
  };
  const context = {
    document,
    fetch: () => Promise.resolve({ json: () => Promise.resolve(uiState) }),
    setInterval: () => 0,
    setTimeout: (fn) => 0,
    clearTimeout: () => {},
    Date,
    console,
  };
  vm.createContext(context);
  vm.runInContext(js, context);
  await context.refresh();   // `render()` returns early until a state has arrived
  return { context, nodes };
}

function tabClasses(nodes) {
  const out = {};
  for (const b of nodes.tabs.children) out[b.dataset.k] = b.className;
  return out;
}

const checks = [];
function check(name, ok) { checks.push([name, ok]); }

// 1. Selected and running: the board's uppercase "TIMER" must still colour it.
{
  const { context, nodes } = await run({
    mode: "TIMER", clock: "08:45:00", valid: 1, relays: [1, 0, 0, 0, 0, 0],
    timer: { set: 300, left: 245, run: 1 }, cycle: { p: 120, r: 60, run: 0, left: 0 },
    clockCfg: { on: 1080, off: 1320, en: 0 }, thermo: { t: -999, thr: 25, auto: 0, sensor: 0 },
    wifi: { ssid: "", ip: "" },
  });
  const c = tabClasses(nodes);
  check("selected timer is active", /\bactive\b/.test(c.timer));
  check("running timer is green", /\brunning\b/.test(c.timer));
  check("other tabs stay plain", c.cycle === "tab");
  check("mode banner names the Thai mode", nodes.modeNow.textContent === "นับถอยหลัง");
  check("panel follows the uppercase mode", /tLeft/.test(nodes.panel.innerHTML));
}

// 2. Selected but idle (clock schedule off) keeps the selection colour.
{
  const { context, nodes } = await run({
    mode: "CLOCK", clock: "08:45:00", valid: 1, relays: [0, 0, 0, 0, 0, 0],
    timer: { set: 300, left: 300, run: 0 }, cycle: { p: 120, r: 60, run: 0, left: 0 },
    clockCfg: { on: 1080, off: 1320, en: 0 }, thermo: { t: -999, thr: 25, auto: 0, sensor: 0 },
    wifi: { ssid: "", ip: "" },
  });
  const c = tabClasses(nodes);
  check("selected clock is active", /\bactive\b/.test(c.clock));
  check("idle clock is not green", !/\brunning\b/.test(c.clock));
}

// 3. A running mode keeps its colour even when another tab is selected.
{
  const { context, nodes } = await run({
    mode: "MANUAL", clock: "08:45:00", valid: 1, relays: [0, 0, 0, 0, 0, 0],
    timer: { set: 300, left: 245, run: 1 }, cycle: { p: 120, r: 60, run: 0, left: 0 },
    clockCfg: { on: 1080, off: 1320, en: 0 }, thermo: { t: -999, thr: 25, auto: 0, sensor: 0 },
    wifi: { ssid: "", ip: "" },
  });
  const c = tabClasses(nodes);
  check("manual is selected", /\bactive\b/.test(c.manual));
  check("timer still shows it is working", /\bbg\b/.test(c.timer));
  check("background work does not look selected", !/\bactive\b/.test(c.timer));
}

let bad = 0;
for (const [name, ok] of checks) {
  console.log(`${ok ? "ok  " : "FAIL"} ${name}`);
  if (!ok) bad++;
}
console.log(bad ? `${bad} check(s) failed` : `all ${checks.length} checks passed`);
process.exit(bad ? 1 : 0);
