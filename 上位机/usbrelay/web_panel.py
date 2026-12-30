"""自包含 Web 远程面板（V1.5）：浏览器直接调用本机 REST，无需安装 Python 前端。"""

from __future__ import annotations

PANEL_HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI Relay 8CH · Web 控制面板</title>
<style>
:root{--bg:#050a12;--panel:#0b1522;--card:#0d1a2a;--line:#173049;--text:#e6f1ff;
--muted:#6e879e;--cyan:#00e5ff;--green:#00ffa3;--magenta:#ff3d9a;--amber:#ffb020}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(1200px 600px at 20% -10%,#0a2333 0%,var(--bg) 60%);
color:var(--text);font:14px/1.5 "Microsoft YaHei",-apple-system,"Segoe UI",sans-serif}
main{max-width:1280px;margin:auto;padding:18px 14px 40px}
header{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;
padding:14px 16px;border:1px solid var(--line);border-radius:12px;background:linear-gradient(180deg,#0a1725,#08111c)}
h1{margin:0;font-size:19px;letter-spacing:.5px}h1 span{color:var(--cyan)}
.sub{color:var(--muted);font-size:12px}
.pill{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;
border:1px solid var(--line);font-size:12px;color:var(--muted)}
.dot{width:8px;height:8px;border-radius:50%;background:var(--magenta)}
.dot.on{background:var(--green);box-shadow:0 0 8px var(--green)}
section{margin-top:14px;border:1px solid var(--line);border-radius:12px;background:var(--panel);padding:14px}
section h2{margin:0 0 10px;font-size:14px;color:var(--cyan);font-weight:600;letter-spacing:.5px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}
.card{border:1px solid var(--line);border-radius:10px;background:var(--card);padding:12px}
.card .row{display:flex;align-items:center;justify-content:space-between;gap:8px}
.card .name{font-weight:600}.card .meta{color:var(--muted);font-size:11px;margin-top:2px}
.state{font-size:12px;color:var(--muted)}.state.on{color:var(--green)}
.btns{display:flex;gap:6px;margin-top:10px}
button{cursor:pointer;border-radius:8px;border:1px solid var(--line);background:#0a1a2a;color:var(--text);
padding:7px 11px;font:12px "Microsoft YaHei",sans-serif;transition:.15s}
button:hover{border-color:var(--cyan);color:var(--cyan)}
button.primary{background:linear-gradient(180deg,#00e5ff,#00a4c4);border:0;color:#03151c;font-weight:700}
button.on{background:#0b3a2c;border-color:var(--green);color:var(--green)}
button.off{background:#3a0b22;border-color:var(--magenta);color:var(--magenta)}
button:disabled{opacity:.45;cursor:not-allowed}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{padding:7px 8px;border-bottom:1px solid var(--line);text-align:left}
th{color:var(--muted);font-weight:500}td.mono,pre,.mono{font-family:Consolas,monospace}
pre{margin:8px 0 0;padding:10px;border-radius:8px;background:#050e18;border:1px solid var(--line);
max-height:240px;overflow:auto;font-size:11px;color:#9fd8ff;white-space:pre-wrap;word-break:break-all}
input,select,textarea{background:#071322;border:1px solid var(--line);border-radius:8px;color:var(--text);
padding:8px 10px;font:12px Consolas,monospace;width:100%}
textarea{min-height:96px;resize:vertical}
.form{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px;align-items:end}
label{display:block;color:var(--muted);font-size:11px;margin-bottom:4px}
.actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.ok{color:var(--green)}.bad{color:var(--magenta)}.warn{color:var(--amber)}
footer{margin-top:18px;color:#3b5570;font-size:11px;text-align:center}
</style></head><body><main>
<header>
  <div><h1>AI RELAY <span>8CH</span> · Web 面板</h1>
  <div class="sub">免驱 USB HID · 8 路继电器 + AIN0~AIN7 仪器接口 · 协议解码 / 寿命测试</div></div>
  <div class="actions">
    <span class="pill"><i id="devDot" class="dot"></i><span id="devText">连接中…</span></span>
    <span class="pill">固件 <b id="fwText" class="mono">--</b></span>
    <select id="devSel" style="width:190px" title="按序列号选择设备"></select>
    <button onclick="loadDevices()">刷新设备</button>
  </div>
</header>

<section><h2>继电器通道</h2>
  <div class="grid" id="channels"></div>
  <div class="actions">
    <button class="primary" onclick="allChannels('on')">全部导通</button>
    <button onclick="allChannels('off')">全部断开</button>
    <button onclick="post('/api/stop',{channel:0})">停止全部定时</button>
    <span id="chMsg" class="sub"></span>
  </div>
</section>

<section><h2>电压表 · AIN0~AIN7</h2>
  <div style="overflow:auto"><table><thead><tr><th>通道</th><th>引脚</th><th>平均值</th>
  <th>最小</th><th>最大</th><th>纹波</th></tr></thead><tbody id="voltBody">
  <tr><td colspan="6" class="sub">读取中…</td></tr></tbody></table></div>
</section>

<section><h2>协议解码 · 断言</h2>
  <div class="form">
    <div style="grid-column:span 2"><label>十六进制数据</label>
      <input id="decHex" value="01 03 02 12 34 B5 33" spellcheck="false"></div>
    <div><label>帧模式</label><select id="decMode">
      <option value="modbus">Modbus RTU</option><option value="auto">自动</option>
      <option value="line">按行</option><option value="raw">整段</option>
      <option value="fixed">固定长度</option></select></div>
    <div><label>固定长度 / 分隔符</label><input id="decArg" value="" placeholder="固定长度时填字节数"></div>
    <div><button class="primary" onclick="decodeNow()">解码</button></div>
  </div>
  <pre id="decOut">等待解码…</pre>
</section>

<section><h2>触点寿命测试 · IEC 61810-2</h2>
  <div class="form">
    <div><label>通道</label><select id="lifeCh"></select></div>
    <div><label>循环次数</label><input id="lifeCycles" type="number" value="100" min="1"></div>
    <div><label>吸合 ms</label><input id="lifeOn" type="number" value="100" min="1"></div>
    <div><label>断开 ms</label><input id="lifeOff" type="number" value="100" min="0"></div>
    <div><label>反馈 AIN（-1 不接）</label><input id="lifePin" type="number" value="-1" min="-1" max="7"></div>
    <div><button class="primary" id="lifeStart" onclick="lifeStart()">开始</button></div>
    <div><button class="off" onclick="post('/api/lifetest/stop',{})">停止</button></div>
  </div>
  <pre id="lifeOut">未运行</pre>
</section>

<section><h2>测试序列</h2>
  <textarea id="seqText">{
  "name": "Web 快速验证",
  "steps": [
    {"type": "all_off"},
    {"type": "on", "channel": 1},
    {"type": "delay", "ms": 200},
    {"type": "assert", "source": "relay", "channel": 1, "equals": 1},
    {"type": "volt", "mask": 255, "samples": 4, "name": "v"},
    {"type": "off", "channel": 1}
  ]
}</textarea>
  <div class="actions"><button class="primary" onclick="runSeq()">运行序列</button>
  <span class="sub">失败即停，结果显示每步 PASS / FAIL</span></div>
  <pre id="seqOut">未运行</pre>
</section>

<footer>AI Relay 8CH · Web 面板 v1.5 · 数据每 1.5s 自动刷新</footer>
</main>
<script>
const $ = (id) => document.getElementById(id);
async function api(path, options){
  const resp = await fetch(path, Object.assign({headers:{'Content-Type':'application/json'}}, options||{}));
  let data; try{ data = await resp.json(); }catch(e){ data = {ok:false,error:'非 JSON 应答'}; }
  if(!resp.ok || data.ok === false) throw new Error(data.error || ('HTTP '+resp.status));
  return data;
}
function post(path, body){ return api(path,{method:'POST',body:JSON.stringify(body||{})}); }
function put(path, body){ return api(path,{method:'PUT',body:JSON.stringify(body||{})}); }

function chCard(n, ch){
  const on = !!(ch && ch.state);
  const active = !!(ch && ch.active);
  return `<div class="card"><div class="row"><div><div class="name">CH${n}
    <span class="state ${on?'on':''}">${on?'吸合':'断开'}</span></div>
    <div class="meta">${ch?ch.port+' / '+ch.net+' / '+ch.pin:''}${active?' · 定时中':''}</div></div>
    <button class="${on?'on':'off'}" onclick="toggle(${n})">${on?'OFF':'ON'}</button></div>
    <div class="btns"><button onclick="setCh(${n},true)">吸合</button>
    <button onclick="setCh(${n},false)">断开</button>
    <button onclick="pulse(${n})">脉冲</button></div></div>`;
}
async function refresh(){
  try{
    const d = await api('/api/channels');
    const list = d.channels || [];
    $('channels').innerHTML = list.map((ch,i)=>chCard(ch.channel||i+1,ch)).join('');
    $('devDot').className = 'dot on'; $('devText').textContent = '已连接';
  }catch(e){
    $('devDot').className = 'dot'; $('devText').textContent = e.message;
  }
  try{
    const v = await api('/api/ain/volt?mask=255&samples=4');
    $('voltBody').innerHTML = (v.values||[]).map(item=>`<tr><td>AIN${item.index}</td>
      <td class="mono">${item.pin||''}</td><td class="mono ok">${item.avg_v.toFixed(3)} V</td>
      <td class="mono">${item.min_v.toFixed(3)}</td><td class="mono">${item.max_v.toFixed(3)}</td>
      <td class="mono ${item.ripple_mv>100?'warn':''}">${item.ripple_mv} mV</td></tr>`).join('');
  }catch(e){ $('voltBody').innerHTML = `<tr><td colspan="6" class="bad">${e.message}</td></tr>`; }
}
async function setCh(n,on){ try{ await post(`/api/channels/${n}/${on?'on':'off'}`,{}); refresh(); }catch(e){ $('chMsg').textContent=e.message; } }
async function toggle(n){ try{ await post(`/api/channels/${n}/toggle`,{}); refresh(); }catch(e){ $('chMsg').textContent=e.message; } }
async function pulse(n){ try{ await post(`/api/channels/${n}/pulse`,{on_ms:300}); setTimeout(refresh,350); }catch(e){ $('chMsg').textContent=e.message; } }
async function allChannels(state){ try{ await post('/api/all',{state}); $('chMsg').textContent=''; refresh(); }catch(e){ $('chMsg').textContent=e.message; } }

async function loadDevices(){
  try{
    const d = await api('/api/devices');
    const items = d.devices || [];
    $('devSel').innerHTML = items.map(x=>`<option value="${x.serial||''}" ${x.active?'selected':''}>
      ${x.serial||'无序列号'} · ${x.mode.toUpperCase()} ${x.pid?'0x'+x.pid.toString(16):''}</option>`).join('')
      || '<option value="">未发现设备</option>';
    const dev = await api('/api/device');
    $('devDot').className = 'dot ' + (dev.device.connected?'on':'');
    $('devText').textContent = dev.device.connected ? ('已连接 ' + (dev.device.serial||'')) : '离线';
    $('fwText').textContent = (dev.device.info && dev.device.info.firmware) || '--';
  }catch(e){ $('devText').textContent = e.message; $('devDot').className='dot'; }
}
$('devSel').addEventListener('change', async (ev)=>{
  try{ await post('/api/device/select',{serial:ev.target.value}); await loadDevices(); refresh(); }
  catch(e){ $('devText').textContent = e.message; }
});

async function decodeNow(){
  try{
    const mode = $('decMode').value;
    const body = {data:$('decHex').value, frame:mode};
    const arg = $('decArg').value.trim();
    if(mode==='fixed' && arg) body.length = parseInt(arg,10);
    if(mode==='line' && arg) body.delimiter = arg;
    const r = await post('/api/decode', body);
    $('decOut').textContent = (r.count||0) + ' 帧 / ' + (r.bytes||0) + ' 字节\n'
      + (r.frames||[]).map(f=>{
        let s = '#'+f.index+' '+f.hex;
        if(f.function!==undefined) s += '  地址 '+f.addr+'  '+f.function_name+' ['+f.type+']'
          + (f.values!==undefined?('  值 '+JSON.stringify(f.values)):'')
          + (f.crc_ok?'  CRC✓':'  CRC✗') + (f.exception_text?('  '+f.exception_text):'');
        else if(f.text) s += '  "'+f.text+'"';
        return s;
      }).join('\n');
  }catch(e){ $('decOut').textContent = '解码失败：' + e.message; }
}

let lifeTimer = null;
async function lifeStart(){
  try{
    const body = {channel:parseInt($('lifeCh').value,10), cycles:parseInt($('lifeCycles').value,10),
      on_ms:parseInt($('lifeOn').value,10), off_ms:parseInt($('lifeOff').value,10),
      verify_pin:parseInt($('lifePin').value,10), wait:false};
    const r = await post('/api/lifetest/start', body);
    $('lifeOut').textContent = r.started ? '寿命测试已启动…' : JSON.stringify(r);
    if(lifeTimer) clearInterval(lifeTimer);
    lifeTimer = setInterval(lifeStatus, 800);
  }catch(e){ $('lifeOut').textContent = '启动失败：' + e.message; }
}
async function lifeStatus(){
  try{
    const r = await api('/api/lifetest/status');
    const s = r.state || {};
    if(s.running){
      $('lifeOut').textContent = `运行中 ${s.done}/${s.target} · 误动作 ${s.misses||0} · 连续 ${s.consecutive||0}`;
    }else if(r.result){
      const q = r.result;
      $('lifeOut').textContent = `判定 ${q.verdict} · 完成 ${q.cycles_done}/${q.target_cycles} 次`
        + ` · 误动作 ${q.misses} · 连续 ${q.consecutive_misses} · 耗时 ${q.duration_s}s`
        + (q.error?('\n'+q.error):'');
      if(lifeTimer){ clearInterval(lifeTimer); lifeTimer = null; }
    }
  }catch(e){ $('lifeOut').textContent = e.message; }
}
async function runSeq(){
  $('seqOut').textContent = '运行中…';
  try{
    const sequence = JSON.parse($('seqText').value);
    const r = await post('/api/sequence/run', {sequence, wait:true});
    const q = r.result || {};
    const lines = (q.steps||[]).map(s=>`${s.ok?'✓':'✗'} #${s.index} ${s.type}`
      + (s.error?('  '+s.error):'')
      + (s.data && s.data.value!==undefined?('  → '+JSON.stringify(s.data.value)):''));
    $('seqOut').textContent = `结果 ${q.ok?'PASS':'FAIL'} · ${q.duration_s||0}s\n` + lines.join('\n');
  }catch(e){ $('seqOut').textContent = '序列失败：' + e.message; }
}

(function init(){
  $('lifeCh').innerHTML = Array.from({length:8},(_,i)=>`<option value="${i+1}">CH${i+1}</option>`).join('');
  loadDevices(); refresh(); lifeStatus();
  setInterval(refresh, 1500);
  setInterval(()=>{ if(lifeTimer) lifeStatus(); }, 2500);
})();
</script></body></html>"""
