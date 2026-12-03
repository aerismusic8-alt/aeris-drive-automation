// Runs the phone UI's own script against a fake DOM.
//
// Two bugs this pins, both reported by K on 2026-12-03:
//  * the board reports `mode` as "TIMER"/"CLOCK" (MODE_NAMES) while the tabs are
//    keyed "timer"/"clock", so a direct comparison wiped the tap's colour on the
//    next poll ("ตอนใช้งานให้มีสีค้างไว้เลย");
//  * the cycle form said "ทุก 5 นาที / ทำงาน 1 นาที" and then counted down 4:00,
//    because the board's period already includes the run ("เวลาหายไป 1 นาที").
// The form now asks for เปิด + พัก and sends period = on + rest.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const src = readFileSync(new URL("./webui.h", import.meta.url), "utf8");
const html = src.split('R"HTML(')[1].split(')HTML"')[0];
const js = html.match(/<script>\n(const MODES[\s\S]*?)<\/script>/)[1];

function makeDom() {
  const nodes = {};
  const element = (id) => {
    const el = {
      id, className: "", dataset: {}, children: [], textContent: "", value: "", style: {},
      appendChild(child) { this.children.push(child); },
    };
    Object.defineProperty(el, "innerHTML", {
      get() { return el._html || ""; },
      set(v) {
        el._html = v;
        if (v === "") { el.children = []; return; }
        // register the ids the markup declares so the code can reach them
        for (const m of v.matchAll(/id="([^"]+)"/g)) if (!nodes[m[1]]) nodes[m[1]] = element(m[1]);
      },
    });
    return el;
  };
  const document = {
    getElementById: (id) => (nodes[id] ||= element(id)),
    createElement: () => element(""),
  };
  return { document, nodes };
}

async function run(uiState) {
  const { document, nodes } = makeDom();
  const urls = [];
  const context = {
    document,
    fetch: (u) => { urls.push(String(u)); return Promise.resolve({ json: () => Promise.resolve(uiState) }); },
    setInterval: () => 0,
    setTimeout: () => 0,
    clearTimeout: () => {},
    Date,
    console,
  };
  vm.createContext(context);
  vm.runInContext(js, context);
  await context.refresh();   // `render()` returns early until a state has arrived
  return { context, nodes, urls };
}

const tabClasses = (nodes) => Object.fromEntries(nodes.tabs.children.map((b) => [b.dataset.k, b.className]));
const checks = [];
const check = (name, ok) => checks.push([name, ok]);

const base = {
  clock: "08:45:00", valid: 1, relays: [0, 0, 0, 0, 0, 0],
  timer: { set: 300, left: 300, run: 0 }, cycle: { p: 360, r: 60, run: 0, left: 0 },
  clockCfg: { on: 1080, off: 1320, en: 0 }, thermo: { t: -999, thr: 25, auto: 0, sensor: 0 },
  wifi: { ssid: "", ip: "" },
};

// 1. Selected and running, with the board's uppercase mode name.
{
  const { nodes } = await run({ ...base, mode: "TIMER", relays: [1, 0, 0, 0, 0, 0],
    timer: { set: 300, left: 245, run: 1 } });
  const c = tabClasses(nodes);
  check("selected timer is active", /\bactive\b/.test(c.timer));
  check("running timer is green", /\brunning\b/.test(c.timer));
  check("other tabs stay plain", c.cycle === "tab");
  check("mode banner names the Thai mode", nodes.modeNow.textContent === "นับถอยหลัง");
  check("panel follows the uppercase mode", /tLeft/.test(nodes.panel.innerHTML));
}

// 2. Selected but idle keeps the selection colour.
{
  const { nodes } = await run({ ...base, mode: "CLOCK" });
  const c = tabClasses(nodes);
  check("selected clock is active", /\bactive\b/.test(c.clock));
  check("idle clock is not green", !/\brunning\b/.test(c.clock));
}

// 3. A mode that keeps working in the background keeps a marker.
{
  const { nodes } = await run({ ...base, mode: "MANUAL", timer: { set: 300, left: 245, run: 1 } });
  const c = tabClasses(nodes);
  check("manual is selected", /\bactive\b/.test(c.manual));
  check("timer still shows it is working", /\bbg\b/.test(c.timer));
  check("background work does not look selected", !/\bactive\b/.test(c.timer));
}

// 4. Cycle panel speaks in ON + REST, and the form converts back to a period.
{
  const { context, nodes, urls } = await run({
    ...base, mode: "CYCLE",
    cycle: { p: 360, r: 60, run: 1, left: 180 },
  });
  check("cycle counts down to the next change", nodes.cLeft.textContent === "03:00");
  check("cycle says what happens next", /จะเปิดใน/.test(nodes.cPhase.textContent));
  check("cycle spells out the round", nodes.cSum.textContent === "รอบละ 6:00 · เปิด 1:00 · พัก 5:00");
  check("form shows the run minutes", String(nodes.cRun.value) === "1");
  check("form shows the rest minutes", String(nodes.cPer.value) === "5");
  context.saveCycle(1);
  const q = urls.find((u) => u.includes("cycle_set")) || "";
  check("start sends period = on + rest", /period=6\b/.test(q));
  check("start sends the run minutes", /run=1\b/.test(q));
  check("start asks for a fresh round", /cycle_start=1/.test(q));
}

let bad = 0;
for (const [name, ok] of checks) {
  console.log(`${ok ? "ok  " : "FAIL"} ${name}`);
  if (!ok) bad++;
}
console.log(bad ? `${bad} check(s) failed` : `all ${checks.length} checks passed`);
process.exit(bad ? 1 : 0);
