#ifndef WEBUI_H
#define WEBUI_H

// Served from flash; kept in its own header so the sketch stays readable.
static const char WEBUI_HTML[] PROGMEM = R"HTML(<!doctype html>
<html lang="th"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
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
.modebar{display:flex;align-items:center;gap:10px;margin:0 0 12px;font-size:13px;color:var(--dim)}
.modebar b{font-size:15px;color:#fff;background:var(--acc);padding:5px 14px;border-radius:999px;letter-spacing:.5px}
.modebar b.run{background:var(--on);box-shadow:0 0 14px rgba(46,160,67,.45)}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px}
.tab{position:relative;flex:1 1 auto;padding:11px 10px;border-radius:10px;border:1px solid var(--line);background:#0d1117;color:var(--dim);cursor:pointer;font-size:12px;transition:.12s}
.tab.active{background:var(--acc);border-color:#388bfd;color:#fff;font-weight:700;box-shadow:0 0 0 2px rgba(31,111,235,.45),0 0 16px rgba(31,111,235,.4)}
.tab.active::after{content:"✓";position:absolute;top:3px;right:7px;font-size:10px;opacity:.9}
.tab.active.running{background:var(--on);border-color:#2ea043;box-shadow:0 0 0 2px rgba(46,160,67,.45),0 0 16px rgba(46,160,67,.45)}
.tab.bg{border-color:#2ea043;color:#3fb950;font-weight:600}
.tab.bg::after{content:"●";position:absolute;top:3px;right:7px;font-size:9px;color:#3fb950}
.row{display:flex;gap:10px;align-items:center;margin:10px 0}
.row label{flex:0 0 96px;font-size:13px;color:var(--dim)}
input{flex:1;background:#0d1117;border:1px solid var(--line);color:var(--txt);border-radius:10px;padding:11px;font-size:15px;width:100%}
button.act{flex:1;padding:13px;border-radius:10px;border:none;background:var(--acc);color:#fff;font-size:14px;font-weight:600;cursor:pointer}
button.act.stop{background:var(--warn)}
button.act.ghost{background:#21262d;border:1px solid var(--line);color:var(--txt)}
button.wide{width:100%;padding:15px;border-radius:12px;border:none;background:var(--warn);color:#fff;font-size:15px;font-weight:600;margin-top:12px;cursor:pointer}
.big{font-size:40px;font-variant-numeric:tabular-nums;letter-spacing:3px;text-align:center;margin:6px 0}
.dim{color:var(--dim);font-size:12px}
.pill{display:inline-block;padding:3px 10px;border-radius:999px;font-size:11px;background:#21262d;color:var(--dim);margin:0 6px 6px 0}
.pill.ok{background:rgba(35,134,54,.25);color:#3fb950}
.pill.bad{background:rgba(218,54,51,.2);color:#f85149}
#banner{display:none;background:rgba(218,54,51,.9);color:#fff;font-size:12px;text-align:center;padding:7px 10px;letter-spacing:.3px}
#banner.show{display:block}
.presets{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:4px 0 10px}
.presets button{padding:12px 2px;font-size:12px;white-space:nowrap}
.bar{height:8px;border-radius:999px;background:#21262d;overflow:hidden;margin:2px 0 10px}
.bar i{display:block;height:100%;width:0;background:linear-gradient(90deg,#1f6feb,#3fb950);transition:width .4s}
.names{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}
.names .row{margin:0;gap:6px}
.names label{flex:0 0 34px;font-size:11px}
.names input{padding:9px;font-size:13px}
.relay small{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
#toast{position:fixed;left:50%;bottom:18px;transform:translate(-50%,20px);opacity:0;background:#238636;color:#fff;padding:10px 18px;border-radius:999px;font-size:13px;transition:.2s;pointer-events:none;z-index:20}
#toast.show{opacity:1;transform:translate(-50%,0)}
</style></head>
<body>
<header><h1>RELAY PRO</h1><div id="clock">--:--:--</div></header>
<div id="banner"></div>
<main>
<section class="card">
  <h2>รีเลย์ 1-6</h2>
  <div class="grid" id="relays"></div>
  <button class="wide" id="allOff" onclick="allOff()">ปิดทั้งหมด</button>
</section>
<section class="card">
  <h2>โหมดทำงาน</h2>
  <div class="modebar">กำลังใช้: <b id="modeNow">--</b><span id="modeRun"></span></div>
  <div class="tabs" id="tabs"></div>
  <div id="panel"></div>
</section>
<section class="card">
  <h2>ตั้งค่าเครื่อง</h2>
  <div class="row"><label>เวลาบอร์ด</label><button class="act" onclick="syncTime()">ตั้งเวลาจากมือถือ</button></div>
  <div class="row"><label>WiFi บ้าน</label><input id="wSsid" placeholder="ชื่อ WiFi" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
  <div class="row"><label>รหัสผ่าน</label><input id="wPass" type="password" placeholder="รหัส WiFi" autocomplete="off"></div>
  <div class="row"><button class="act" onclick="saveWifi()">เชื่อมต่อ + NTP</button><button class="act ghost" onclick="cmd('ntp_now=1')">ซิงค์เวลา NTP</button></div>
  <div class="dim" id="wifiInfo">—</div>
  <div class="dim" id="netInfo" style="margin-top:6px"></div>
  <h2 style="margin-top:16px">ชื่อช่อง (เก็บในมือถือ)</h2>
  <div class="names" id="names"></div>
  <div class="row"><button class="act ghost" onclick="saveNames()">บันทึกชื่อช่อง</button></div>
  <div class="dim" style="margin-top:6px">เปิดจากคอมพิวเตอร์: ให้คอมต่อ WiFi <b>RelayPro</b> แล้วเปิด http://192.168.4.1 หรือให้บอร์ดเข้าบ้าน WiFi ด้านบน แล้วเปิด http://relaypro.local</div>
</section>
<section class="card">
  <h2>สถานะอุปกรณ์</h2>
  <div id="status" class="dim">กำลังเชื่อมต่อ...</div>
</section>
</main>
<div id="toast"></div>
<script>
const MODES=[["manual","แมนนวล"],["timer","นับถอยหลัง"],["cycle","ทำเป็นรอบ"],["clock","ตั้งเวลา"],["thermo","อุณหภูมิ"]];
const RUN={timer:s=>s.timer.run,cycle:s=>s.cycle.run,clock:s=>s.clockCfg.en,thermo:s=>s.thermo.auto,manual:()=>false};
let st=null,built=null,toastT=0,offArmed=0,offArmedT=0,lastOk=null;
// Channel names live on the phone, not on the board: the firmware has no NVS
// slot for them, and a name is a preference of the person holding the phone.
const LS="relaypro.names";
let NAMES=[];try{NAMES=JSON.parse(localStorage.getItem(LS)||"[]")||[]}catch(e){NAMES=[]}
const buzz=()=>{try{navigator.vibrate&&navigator.vibrate(12)}catch(e){}};
const $=id=>document.getElementById(id);
const norm=m=>String(m||"").toLowerCase();
const mmss=s=>String(Math.floor(s/60)).padStart(2,"0")+":"+String(s%60).padStart(2,"0");
const hhmm=m=>String(Math.floor(m/60)).padStart(2,"0")+":"+String(m%60).padStart(2,"0");
const mss=s=>Math.floor(s/60)+":"+String(s%60).padStart(2,"0");
function toast(msg){const t=$("toast");t.textContent=msg;t.className="show";clearTimeout(toastT);toastT=setTimeout(()=>t.className="",1400)}
async function cmd(q){buzz();toast("ส่งคำสั่งแล้ว");try{await fetch("/api/cmd?"+q)}catch(e){toast("ขาดการเชื่อมต่อ")};setTimeout(refresh,150)}
async function refresh(){
  try{const r=await fetch("/api/state",{cache:"no-store"});st=await r.json();lastOk=new Date();
    $("banner").className="";$("banner").textContent="";
  }catch(e){
    // A dropped link must not blank the screen: the last known state stays up
    // with the time it was true, so nobody reads a stale relay as live.
    $("banner").className="show";
    $("banner").textContent=lastOk?"ขาดการเชื่อมต่อ · ข้อมูลล่าสุด "+lastOk.toTimeString().slice(0,8):"ขาดการเชื่อมต่อ · กำลังลองใหม่";
    $("status").textContent="ขาดการเชื่อมต่อ";
    return;
  }
  render();
}
function allOff(){
  const b=$("allOff");
  if(!offArmed){
    offArmed=1;b.textContent="กดอีกครั้งเพื่อปิดทั้งหมด";b.className="wide armed";
    offArmedT=setTimeout(()=>{offArmed=0;b.textContent="ปิดทั้งหมด";b.className="wide"},4000);
    return;
  }
  offArmed=0;clearTimeout(offArmedT);b.textContent="ปิดทั้งหมด";b.className="wide";
  cmd("alloff=1");
}
function startTimer(min){cmd("timer_set="+min+"&timer_start=1")}
function setCycle(run,rest){cmd("cycle_set=1&period="+(run+rest)+"&run="+run+"&cycle_start=1")}
const esc=v=>String(v==null?"":v).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
function buildNames(){
  let h="";
  for(let i=0;i<6;i++)
    h+=`<div class="row"><label>CH${i+1}</label><input id="n${i+1}" value="${esc(NAMES[i])}" placeholder="เช่น ปั๊มน้ำ" autocomplete="off" spellcheck="false"></div>`;
  $("names").innerHTML=h;
}
function saveNames(){
  const v=[];
  for(let i=0;i<6;i++){const el=$("n"+(i+1));v.push(el?String(el.value||"").trim():"")}
  NAMES=v;
  try{localStorage.setItem(LS,JSON.stringify(v))}catch(e){}
  toast("บันทึกชื่อช่องแล้ว");render();
}
async function keepAwake(){
  // Best effort: a controller page that sleeps mid-tap is a nuisance.
  try{
    if(!navigator.wakeLock)return;
    await navigator.wakeLock.request("screen");
    document.addEventListener("visibilitychange",async()=>{
      if(document.visibilityState==="visible"){try{await navigator.wakeLock.request("screen")}catch(e){}}
    });
  }catch(e){}
}
function buildRelays(){
  const g=$("relays");
  for(let i=0;i<6;i++){const b=document.createElement("button");b.className="relay";b.onclick=()=>cmd("relay="+(i+1));g.appendChild(b)}
}
function paintTabs(sel){
  const cur=norm(sel);
  [...$("tabs").children].forEach(b=>{
    const on=b.dataset.k===cur;
    const run=st?!!RUN[b.dataset.k](st):false;
    // The colour must stay: blue while selected, green while the function is
    // actually working, and it does not depend on the casing the board sends.
    b.className="tab"+(on?" active":"")+(on&&run?" running":"")+(!on&&run?" bg":"");
  });
  const name=(MODES.find(m=>m[0]===cur)||["","--"])[1];
  const b=$("modeNow");b.textContent=name;b.className=(st&&RUN[cur]&&RUN[cur](st))?"run":"";
  $("modeRun").textContent=(st&&RUN[cur]&&RUN[cur](st))?"· กำลังทำงาน":"";
}
function selectMode(k){
  paintTabs(k);
  $("panel").innerHTML=panelFor(k);built=k;setInputs();
  cmd("mode="+k);
}
function buildTabs(){
  const t=$("tabs");t.innerHTML="";
  MODES.forEach(([k,n])=>{const b=document.createElement("button");b.className="tab";b.textContent=n;b.dataset.k=k;b.onclick=()=>selectMode(k);t.appendChild(b)});
}
function panelFor(m){
  if(m==="manual")return `<div class="dim">กดที่รีเลย์ด้านบนเพื่อเปิด/ปิดแต่ละช่อง</div>`;
  if(m==="timer")return `<div class="big" id="tLeft">--:--</div>
    <div class="bar"><i id="tBar"></i></div>
    <div class="presets">${[5,15,30,60].map(n=>`<button class="act ghost" onclick="startTimer(${n})">${n} นาที</button>`).join("")}</div>
    <div class="row"><label>ตั้งเวลา (นาที)</label><input type="number" min="1" max="600" inputmode="numeric" id="tSet"></div>
    <div class="row"><button class="act" onclick="cmd('timer_set='+$('tSet').value+'&timer_start=1')">เริ่ม</button><button class="act stop" onclick="cmd('timer_stop=1')">หยุด</button></div>`;
  if(m==="cycle")return `<div class="big" id="cLeft">--:--</div>
    <div class="bar"><i id="cBar"></i></div>
    <div class="dim" id="cPhase" style="text-align:center;margin:-4px 0 10px">—</div>
    <div class="presets">${[[1,5],[2,10],[5,30],[10,50]].map(([r,p])=>`<button class="act ghost" onclick="setCycle(${r},${p})">${r}:${p}</button>`).join("")}</div>
    <div class="row"><label>เปิด (นาที)</label><input type="number" min="1" max="1440" inputmode="numeric" id="cRun"></div>
    <div class="row"><label>พัก (นาที)</label><input type="number" min="1" max="1440" inputmode="numeric" id="cPer"></div>
    <div class="row"><button class="act" onclick="saveCycle(1)">เริ่มรอบ</button><button class="act stop" onclick="cmd('cycle_stop=1')">หยุดรอบ</button></div>
    <div class="dim" id="cSum"></div>`;
  if(m==="clock")return `<div class="row"><label>เปิด</label><input type="time" id="kOn"></div>
    <div class="row"><label>ปิด</label><input type="time" id="kOff"></div>
    <div class="row"><button class="act" onclick="saveClock()">บันทึกเวลา</button><button class="act" id="kEn" onclick="cmd('clock_toggle=1')">เปิด/ปิดตาราง</button></div>
    <div class="dim">ถ้าไฟดับ เวลาบอร์ดจะหาย — กด "ตั้งเวลาจากมือถือ" ที่การ์ดด้านล่าง</div>`;
  if(m==="thermo")return `<div class="big" id="thNow">--</div>
    <div class="row"><label>จุดตัด (°C)</label><input type="number" step="0.5" min="5" max="40" inputmode="decimal" id="thSet"></div>
    <div class="row"><button class="act" onclick="saveThr()">บันทึก</button><button class="act" onclick="cmd('thermo_toggle=1')">โหมด AUTO/MAN</button></div>`;
  return "";
}
function saveCycle(start){
  const run=Math.max(1,+$("cRun").value||1), rest=Math.max(1,+$("cPer").value||1);
  cmd("cycle_set=1&period="+(run+rest)+"&run="+run+(start?"&cycle_start=1":""));
}
function saveClock(){cmd("clock_set=1&on="+$("kOn").value+"&off="+$("kOff").value)}
function saveThr(){cmd("thermo_set=1&thr="+$("thSet").value)}
function syncTime(){const d=new Date();cmd("time_set=1&h="+d.getHours()+"&m="+d.getMinutes())}
function saveWifi(){cmd("wifi_set=1&ssid="+encodeURIComponent($("wSsid").value.trim())+"&pass="+encodeURIComponent($("wPass").value))}
function render(){
  if(!st)return;
  $("clock").textContent=st.clock;
  const g=$("relays");
  st.relays.forEach((v,i)=>{const b=g.children[i];b.className="relay"+(v?" on":"");
    b.innerHTML="CH"+(i+1)+"<small>"+esc(NAMES[i]||(v?"ON":"OFF"))+"</small>"});
  paintTabs(st.mode);
  const cur=norm(st.mode);
  if(built!==cur){$("panel").innerHTML=panelFor(cur);built=cur;setInputs()}
  if(cur==="timer"&&$("tLeft")){
    $("tLeft").textContent=mmss(st.timer.left)+(st.timer.run?"":" ⏸");
    if($("tBar"))$("tBar").style.width=(st.timer.set?Math.min(100,100*st.timer.left/st.timer.set):0)+"%";
  }
  if(cur==="cycle"&&$("cLeft")){
    const on=!!st.relays[0];
    $("cLeft").textContent=st.cycle.run?mmss(st.cycle.left):"--:--";
    $("cPhase").textContent=st.cycle.run?(on?"กำลังเปิด · จะปิดใน "+mmss(st.cycle.left):"พักอยู่ · จะเปิดใน "+mmss(st.cycle.left)):"หยุดอยู่";
    $("cSum").textContent="รอบละ "+mss(st.cycle.p)+" · เปิด "+mss(st.cycle.r)+" · พัก "+mss(Math.max(0,st.cycle.p-st.cycle.r));
    const span=on?st.cycle.r:Math.max(1,st.cycle.p-st.cycle.r);
    if($("cBar"))$("cBar").style.width=(st.cycle.run?Math.min(100,100*(1-st.cycle.left/span)):0)+"%";
  }
  if(cur==="thermo"&&$("thNow"))$("thNow").textContent=st.thermo.t>-100?st.thermo.t.toFixed(1)+"°C":"-- °C";
  $("wifiInfo").textContent=st.wifi.ssid?(st.wifi.ip?"ต่อ WiFi "+st.wifi.ssid+" แล้ว · IP "+st.wifi.ip:"ตั้ง WiFi "+st.wifi.ssid+" แล้ว แต่ยังไม่เชื่อมต่อ"):"ยังไม่ได้ตั้ง WiFi (NTP ใช้ไม่ได้)";
  $("netInfo").textContent=st.wifi.ip?"ในวง WiFi เดียวกันเปิด: http://relaypro.local หรือ http://"+st.wifi.ip:"";
  $("status").innerHTML=`<span class="pill ${st.valid?"ok":"bad"}">${st.valid?"นาฬิกาตั้งแล้ว":"ยังไม่ตั้งนาฬิกา"}</span>`+
    `<span class="pill">เซนเซอร์: ${["ไม่มี","DS18B20","DHT11"][st.thermo.sensor]}</span>`+
    `<span class="pill">โหมด: ${(MODES.find(m=>m[0]===cur)||[0,st.mode])[1]}</span>`+
    `<div style="margin-top:8px">ตารางเวลา ${hhmm(st.clockCfg.on)} - ${hhmm(st.clockCfg.off)} (${st.clockCfg.en?"เปิด":"ปิด"})</div>`;
}
function setInputs(){
  if(!st)return;
  if($("tSet"))$("tSet").value=Math.round(st.timer.set/60);
  if($("cRun"))$("cRun").value=Math.round(st.cycle.r/60);
  if($("cPer"))$("cPer").value=Math.max(1,Math.round((st.cycle.p-st.cycle.r)/60));
  if($("kOn"))$("kOn").value=hhmm(st.clockCfg.on);
  if($("kOff"))$("kOff").value=hhmm(st.clockCfg.off);
  if($("thSet"))$("thSet").value=st.thermo.thr;
  if($("wSsid")&&!$("wSsid").value)$("wSsid").value=st.wifi.ssid||"";
}
buildRelays();buildTabs();buildNames();keepAwake();refresh();setInterval(refresh,1200);
</script></body></html>)HTML";

#endif
