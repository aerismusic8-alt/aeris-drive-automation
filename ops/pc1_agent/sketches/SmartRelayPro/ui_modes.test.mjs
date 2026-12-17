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
        // Register the ids the markup declares so the code can reach them, and
        // honour a value="..." attribute: a real browser paints it, so a test
        // that ignored it would pass a page that only works on reload.
        for (const m of v.matchAll(/id="([^"]+)"([^>]*)>/g)) {
          if (nodes[m[1]]) continue;
          const el = element(m[1]);
          const val = /value="([^"]*)"/.exec(m[2]);
          if (val) {
            el.value = val[1].replace(/&quot;/g, '"').replace(/&lt;/g, "<")
              .replace(/&gt;/g, ">").replace(/&amp;/g, "&");
          }
          nodes[m[1]] = el;
        }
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

async function run(uiState, opts = {}) {
  const { document, nodes } = makeDom();
  const urls = [];
  const store = opts.store || new Map();
  let calls = 0;
  const context = {
    document,
    fetch: (u) => {
      urls.push(String(u));
      calls++;
      if (opts.failFetch || (opts.failAfter && calls > opts.failAfter)) {
        return Promise.reject(new Error("offline"));
      }
      return Promise.resolve({ json: () => Promise.resolve(uiState) });
    },
    localStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
    },
    navigator: {},
    setInterval: () => 0,
    setTimeout: () => 0,
    clearTimeout: () => {},
    Date,
    console,
  };
  vm.createContext(context);
  vm.runInContext(js, context);
  await context.refresh();   // `render()` returns early until a state has arrived
  return { context, nodes, urls, store };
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

// 5. A preset is one tap: it sets the minutes and starts in the same request.
{
  const { context, nodes, urls } = await run({
    ...base, mode: "TIMER", relays: [1, 0, 0, 0, 0, 0],
    timer: { set: 300, left: 150, run: 1 },
  });
  check("timer bar follows the countdown", nodes.tBar.style.width === "50%");
  context.startTimer(15);
  const q = urls.find((u) => u.includes("timer_set")) || "";
  check("preset sends the minutes", /timer_set=15\b/.test(q));
  check("preset starts without a second tap", /timer_start=1/.test(q));
}

// 6. Cycle presets speak in ON:REST, like the form.
{
  const { context, urls } = await run({ ...base, mode: "CYCLE" });
  context.setCycle(1, 5);
  const q = urls.find((u) => u.includes("cycle_set")) || "";
  check("cycle preset sends period = on + rest", /period=6\b/.test(q));
  check("cycle preset sends the run minutes", /run=1\b/.test(q));
  check("cycle preset starts a fresh round", /cycle_start=1/.test(q));
}

// 7. Channel names are the phone's, survive a reload, and cannot break markup.
{
  const store = new Map();
  const first = await run({ ...base, mode: "MANUAL" }, { store });
  first.nodes.n1.value = 'ปั๊ม "ใหญ่"';
  first.context.saveNames();
  check("a name is stored on the phone",
        JSON.parse(store.get("relaypro.names"))[0] === 'ปั๊ม "ใหญ่"');
  check("a quote in a name is escaped",
        /&quot;/.test(first.nodes.relays.children[0].innerHTML));
  check("the relay shows the name", /ปั๊ม/.test(first.nodes.relays.children[0].innerHTML));
  const second = await run({ ...base, mode: "MANUAL" }, { store });
  check("the name survives a reload", second.nodes.n1.value === 'ปั๊ม "ใหญ่"');
}

// 8. "All off" is two taps: a mistap must not cut the house.
{
  const { context, nodes, urls } = await run({ ...base, mode: "MANUAL" });
  context.allOff();
  check("one tap only arms the button", !urls.some((u) => u.includes("alloff")));
  check("the button says what the second tap does", /กดอีกครั้ง/.test(nodes.allOff.textContent));
  context.allOff();
  check("the second tap turns everything off", urls.some((u) => u.includes("alloff=1")));
}

// 9. A dropped link keeps the last picture and says how old it is.
{
  const { context, nodes } = await run({ ...base, mode: "MANUAL" }, { failAfter: 1 });
  await context.refresh();
  check("a dropped link shows a banner", nodes.banner.className === "show");
  check("the banner says the data is old", /ข้อมูลล่าสุด/.test(nodes.banner.textContent));
  check("the last state stays on screen", nodes.clock.textContent === "08:45:00");
}

let bad = 0;
for (const [name, ok] of checks) {
  console.log(`${ok ? "ok  " : "FAIL"} ${name}`);
  if (!ok) bad++;
}
console.log(bad ? `${bad} check(s) failed` : `all ${checks.length} checks passed`);
process.exit(bad ? 1 : 0);
