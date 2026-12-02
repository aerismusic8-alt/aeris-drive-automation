#ifndef WEBUI_H
#define WEBUI_H

// Served from flash; kept in its own header so the sketch stays readable.
static const char WEBUI_HTML[] PROGMEM = R"HTML(<!doctype html>
<html lang="th"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#0d1117">
<title>Relay Pro</title>
<style>
:root{--bg:#0d1117;--card:#161b22;--line:#30363d;--txt:#e6edf3;--dim:#8b949e;--on:#238636;--acc:#1f6feb;--warn:#da3633}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans Thai",sans-serif;background:var(--bg);color:var(--txt)}
header{position:sticky;top:0;z-index:5;background:rgba(13,17,23,.96);border-bottom:1px solid var(--line);padding:12px 16px;display:flex;justify-content:space-between;align-items:center}
h1{font-size:15px;margin:0;letter-spacing:2px}
#clock{font-variant-numeric:tabular-nums;color:var(--dim);font-size:14px}
main{padding:12px;display:grid;gap:12px;max-width:760px;margin:0 auto 24px}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px}
h2{font-size:12px;text-transform:uppercase;letter-spacing:1.5px;color:var(--dim);margin:0 0 12px;font-weight:600}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.relay{border:1px solid var(--line);background:#0d1117;border-radius:12px;padding:14px 0;font-size:15px;color:var(--dim);cursor:pointer;transition:.15s;font-weight:600}
.relay.on{background:var(--on);border-color:#2ea043;color:#fff;box-shadow:0 0 12px rgba(46,160,67,.35)}
.relay small{display:block;font-size:10px;opacity:.75;letter-spacing:1px;font-weight:400;margin-top:2px}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px}
.tab{flex:1 1 auto;padding:9px 10px;border-radius:10px;border:1px solid var(--line);background:#0d1117;color:var(--dim);cursor:pointer;font-size:12px}
.tab.active{background:var(--acc);border-color:var(--acc);color:#fff}
.row{display:flex;gap:10px;align-items:center;margin:10px 0}
.row label{flex:0 0 96px;font-size:13px;color:var(--dim)}
input{flex:1;background:#0d1117;border:1px solid var(--line);color:var(--txt);border-radius:10px;padding:11px;font-size:15px;width:100%}
button.act{flex:1;padding:13px;border-radius:10px;border:none;background:var(--acc);color:#fff;font-size:14px;font-weight:600;cursor:pointer}
button.act.stop{background:var(--warn)}
button.wide{width:100%;padding:15px;border-radius:12px;border:none;background:var(--warn);color:#fff;font-size:15px;font-weight:600;margin-top:12px;cursor:pointer}
.big{font-size:40px;font-variant-numeric:tabular-nums;letter-spacing:3px;text-align:center;margin:6px 0}
.dim{color:var(--dim);font-size:12px}
.pill{display:inline-block;padding:3px 10px;border-radius:999px;font-size:11px;background:#21262d;color:var(--dim);margin-right:6px}
.pill.ok{background:rgba(35,134,54,.25);color:#3fb950}
.pill.bad{background:rgba(218,54,51,.2);color:#f85149}
</style></head>
<body>
<header><h1>RELAY PRO</h1><div id="clock">--:--:--</div></header>
<main>
<section class="card">
  <h2>รีเลย์ 1-6</h2>
  <div class="grid" id="relays"></div>
  <button class="wide" onclick="cmd('alloff=1')">ปิดทั้งหมด</button>
</section>
<section class="card">
  <h2>โหมดทำงาน</h2>
  <div class="tabs" id="tabs"></div>
  <div id="panel"></div>
</section>
<section class="card">
  <h2>สถานะอุปกรณ์</h2>
  <div id="status" class="dim">กำลังเชื่อมต่อ...</div>
</section>
</main>
<script>
const MODES=[["manual","แมนนวล"],["timer","นับถอยหลัง"],["cycle","ทำเป็นรอบ"],["clock","ตั้งเวลา"],["thermo","อุณหภูมิ"]];
let st=null,built=null;
const $=id=>document.getElementById(id);
const mmss=s=>String(Math.floor(s/60)).padStart(2,"0")+":"+String(s%60).padStart(2,"0");
const hhmm=m=>String(Math.floor(m/60)).padStart(2,"0")+":"+String(m%60).padStart(2,"0");
async function cmd(q){try{await fetch("/api/cmd?"+q)}catch(e){};setTimeout(refresh,120)}
async function refresh(){
  try{const r=await fetch("/api/state",{cache:"no-store"});st=await r.json()}catch(e){$("status").textContent="ขาดการเชื่อมต่อ";return}
  render();
}
function buildRelays(){
  const g=$("relays");
  for(let i=0;i<6;i++){const b=document.createElement("button");b.className="relay";b.onclick=()=>cmd("relay="+(i+1));g.appendChild(b)}
}
function buildTabs(){
  const t=$("tabs");t.innerHTML="";
  MODES.forEach(([k,n])=>{const b=document.createElement("button");b.className="tab";b.textContent=n;b.dataset.k=k;b.onclick=()=>cmd("mode="+k);t.appendChild(b)});
}
function panelFor(m){
  if(m==="manual")return `<div class="dim">กดที่รีเลย์ด้านบนเพื่อเปิด/ปิดแต่ละช่อง</div>`;
  if(m==="timer")return `<div class="big" id="tLeft">--:--</div>
    <div class="row"><label>ตั้งเวลา (นาที)</label><input type="number" min="1" max="600" id="tSet"></div>
    <div class="row"><button class="act" onclick="cmd('timer_set='+$('tSet').value+'&timer_start=1')">เริ่ม</button><button class="act stop" onclick="cmd('timer_stop=1')">หยุด</button></div>`;
  if(m==="cycle")return `<div class="big" id="cLeft">--:--</div>
    <div class="row"><label>ทุก (นาที)</label><input type="number" min="1" max="1440" id="cPer"></div>
    <div class="row"><label>ทำงาน (นาที)</label><input type="number" min="1" max="1440" id="cRun"></div>
    <div class="row"><button class="act" onclick="saveCycle(1)">เริ่มรอบ</button><button class="act stop" onclick="cmd('cycle_stop=1')">หยุดรอบ</button></div>`;
  if(m==="clock")return `<div class="row"><label>เปิด</label><input type="time" id="kOn"></div>
    <div class="row"><label>ปิด</label><input type="time" id="kOff"></div>
    <div class="row"><button class="act" onclick="saveClock()">บันทึกเวลา</button><button class="act" id="kEn" onclick="cmd('clock_toggle=1')">เปิด/ปิดตาราง</button></div>`;
  if(m==="thermo")return `<div class="big" id="thNow">--</div>
    <div class="row"><label>จุดตัด (°C)</label><input type="number" step="0.5" min="5" max="40" id="thSet"></div>
    <div class="row"><button class="act" onclick="saveThr()">บันทึก</button><button class="act" onclick="cmd('thermo_toggle=1')">โหมด AUTO/MAN</button></div>`;
  return "";
}
function saveCycle(start){cmd("cycle_set=1&period="+$("cPer").value+"&run="+$("cRun").value+(start?"&cycle_start=1":""))}
function saveClock(){cmd("clock_set=1&on="+$("kOn").value+"&off="+$("kOff").value)}
function saveThr(){cmd("thermo_set=1&thr="+$("thSet").value)}
function render(){
  if(!st)return;
  $("clock").textContent=st.clock;
  const g=$("relays");
  st.relays.forEach((v,i)=>{const b=g.children[i];b.className="relay"+(v?" on":"");b.innerHTML="CH"+(i+1)+"<small>"+(v?"ON":"OFF")+"</small>"});
  [...$("tabs").children].forEach(b=>b.className="tab"+(b.dataset.k===st.mode?" active":""));
  if(built!==st.mode){$("panel").innerHTML=panelFor(st.mode);built=st.mode;setInputs()}
  if(st.mode==="timer"&&$("tLeft"))$("tLeft").textContent=mmss(st.timer.left)+(st.timer.run?"":" ⏸");
  if(st.mode==="cycle"&&$("cLeft"))$("cLeft").textContent=mmss(st.cycle.left)+(st.cycle.run?"":" ⏸");
  if(st.mode==="thermo"&&$("thNow"))$("thNow").textContent=st.thermo.t>-100?st.thermo.t.toFixed(1)+"°C":"-- °C";
  $("status").innerHTML=`<span class="pill ${st.valid?"ok":"bad"}">${st.valid?"นาฬิกาตั้งแล้ว":"ยังไม่ตั้งนาฬิกา"}</span>`+
    `<span class="pill">เซนเซอร์: ${["ไม่มี","DS18B20","DHT11"][st.thermo.sensor]}</span>`+
    `<span class="pill">โหมด: ${st.mode}</span>`+
    `<div style="margin-top:8px">ตารางเวลา ${hhmm(st.clockCfg.on)} - ${hhmm(st.clockCfg.off)} (${st.clockCfg.en?"เปิด":"ปิด"})</div>`;
}
function setInputs(){
  if(!st)return;
  if($("tSet"))$("tSet").value=Math.round(st.timer.set/60);
  if($("cPer"))$("cPer").value=Math.round(st.cycle.p/60);
  if($("cRun"))$("cRun").value=Math.round(st.cycle.r/60);
  if($("kOn"))$("kOn").value=hhmm(st.clockCfg.on);
  if($("kOff"))$("kOff").value=hhmm(st.clockCfg.off);
  if($("thSet"))$("thSet").value=st.thermo.thr;
}
buildRelays();buildTabs();refresh();setInterval(refresh,1200);
</script></body></html>)HTML";

#endif
