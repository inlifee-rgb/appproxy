/* 只显示本机 API 的读数。页面状态由最后一次成功的快照驱动。 */
const escapeText = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const logs = [], samples = new Map(), probes = new Map();
const current = () => APPS.find(a => a.id === sel);
const pref = (key, fallback) => {
  try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; }
};
function remember(key, value) {
  try { localStorage.setItem(key, value); } catch { /* 隐私模式只保留本次选择 */ }
}

async function api(path, body) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15000);
  try {
    const res = await fetch('/api/' + path, {
      signal: controller.signal,
      ...(body ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {})
    });
    const data = await res.json();
    if (!res.ok || data.ok === false) throw Error(data.message || '服务请求失败');
    return data;
  } catch (e) {
    if (e.name === 'AbortError') throw Error('等待本地服务超时，请重试');
    if (e instanceof TypeError) throw Error('无法连接本地服务，请重新打开 AppProxy');
    throw e;
  } finally { clearTimeout(timer); }
}

function log(message, level='INFO') {
  const line = document.createElement('div');
  line.innerHTML = `<span class="ts">${new Date().toTimeString().slice(0,8)}</span>
    <span class="lv ${level}">${level}</span><span class="m">${escapeText(message)}</span>`;
  logs.unshift(line);
  if (logs.length > 100) logs.pop();
  $('#log').replaceChildren(...logs);
  $('#ctLog').textContent = logs.length;
}
function notice(text, error=false) {
  const el = $('#notice');
  el.textContent = text;
  el.className = error ? 'on error' : 'on';
  clearTimeout(notice.timer);
  notice.timer = setTimeout(() => el.className='', 3200);
  log(text, error ? 'ERROR' : 'INFO');
}
function confirmAction(title, description) {
  const box = $('#confirmAction');
  box.querySelector('h2').textContent = title;
  box.querySelector('p').textContent = description;
  box.returnValue = 'cancel';
  box.showModal();
  return new Promise(resolve => box.addEventListener('close', () => resolve(box.returnValue === 'ok'), {once:true}));
}
function toggle(button, on) {
  button.classList.toggle('on', on);
  button.setAttribute('role', 'switch');
  button.setAttribute('aria-checked', String(on));
}
function stateOf(a) {
  if (!master && a.enabled) return 'paused';
  if (!a.enabled || !a.outlet) return 'direct';
  const o = oById(a.outlet);
  if (!o) return 'fail';
  if (a.evidence?.to_port) return a.evidence.direct ? 'leak' : 'live';
  if (!o.ok) return 'fail';
  if (a.webApp && !a.command) return 'fail';
  if (!a.procCount) return 'idle';
  if (a.needsRestart) return 'restart';
  return a.evidence?.direct ? 'fail' : 'waiting';
}
const labels = {live:'已生效', leak:'部分生效', direct:'直连', idle:'未启动', fail:'未生效',
  waiting:'等待连接', restart:'待重启', paused:'已暂停'};
function explain(a, o, s) {
  if (s === 'paused') return '自动分流已暂停，原有进程的连接不变。';
  if (s === 'direct') return '启动时不添加代理参数。若刚切换，请重启应用。';
  if (!o) return '原出口已失效，请重新选择。';
  if (s === 'live' && !a.webApp) return '已检测到目标代理连接，未发现其他外部 IPv4 TCP 直连。无需重启。';
  if (s === 'leak') return '同时检测到目标代理和外部直连，请检查是否有其他实例。';
  if (a.monitorOnly) return '当前仅检测连接。请在应用内设置所选代理，联网后可在这里核对。';
  if (!o.relayReady) return '本地认证中转尚未就绪，请稍后刷新。';
  if (!o.tcp) return '出口 TCP 不可达，请检查地址和端口，或切换出口。';
  if (a.webApp) {
    if (!a.command) return '未找到 Edge 或 Chrome，无法打开 Gemini 官方网页版。';
    if (s === 'restart') return '出口已切换。请保存并关闭原网页窗口，再点击“打开网页版”。';
    if (s === 'idle') return '客户端拒绝代理参数。点击下方按钮，经所选出口打开官方网页版，首次使用可能需要登录。';
    if (s === 'live') return '独立网页窗口已连接目标出口。此处只统计网页版，原生客户端保持不变。';
    if (s === 'waiting') return '独立网页窗口已打开，等待检测到代理连接。仅统计网页版。';
  }
  if (a.generic) {
    if (s === 'restart') return '没有找到本次代理启动记录。保存工作后点“重启并挂载”，下次可从托盘选择“代理启动”。';
    if (s === 'fail') return '只检测到外部直连。应用可能忽略代理，请在应用内设置上方出口。';
    if (s === 'idle') return '点击“启动并挂载”，或右击托盘图标选“代理启动”。是否生效以联网后的连接为准。';
    return '已带代理设置启动，等待应用联网。暂未检测到目标代理连接。';
  }
  if (a.manualOnly && s === 'restart') return '检测到外部直连，后台不会自动重启此应用。保存工作后可手动重启并挂载。';
  if (a.manualOnly) return '后台不会自动重启此应用。可手动使用代理启动，联网后再核对实际连接。';
  if (s === 'restart') return '当前进程没有使用所选出口。保存工作后，点击“重启并挂载”，或退出应用后重新打开。';
  if (s === 'fail') return '存在外部直连，未检测到目标代理连接。请核对配置后重启应用。';
  if (s === 'idle') return '程序未运行。启动后可在这里核对实际连接。';
  return '还没有目标代理连接，暂时无法判断分流是否生效。';
}
// 透明底单色图案在相近主题色上容易消失。每个图标只采样一次。
const iconPlates = new Map();
document.addEventListener('load', e => {
  const img = e.target;
  if (!img.matches?.('.app-icon img')) return;
  const key = img.getAttribute('src');
  if (!iconPlates.has(key)) {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 16;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.drawImage(img, 0, 0, 16, 16);
    const pixels = ctx.getImageData(0,0,16,16).data;
    let brightness = 0, weight = 0;
    for (let i=0;i<pixels.length;i+=4) {
      brightness += (.21*pixels[i]+.72*pixels[i+1]+.07*pixels[i+2])*pixels[i+3];
      weight += pixels[i+3];
    }
    const tone = brightness / weight;
    if (iconPlates.size >= 512) iconPlates.clear();
    iconPlates.set(key, tone < 124 ? 'dark' : tone > 218 ? 'light' : '');
  }
  img.dataset.tone = iconPlates.get(key);
}, true);
function appIcon(app, lazy=false) {
  const key = app.iconKey || '';
  const initial = Array.from((app.name || app.exe || '?').trim())[0] || '?';
  const img = /^[0-9a-f]{32}$/.test(key)
    ? '<img src="/api/icon/' + key + '" alt="" draggable="false" loading="' + (lazy?'lazy':'eager') + '">'
    : '';
  return '<span class="app-icon" aria-hidden="true" data-initial="' + escapeText(initial.toUpperCase()) + '">' + img + '</span>';
}
document.addEventListener('error', e => {
  if (e.target.matches?.('.app-icon img')) e.target.remove();
}, true);
function trend(a) {
  const history = samples.get(a.id) || [];
  const max = Math.max(...history,1);
  return '<span class="history" title="最近 12 次采样的代理连接数">' +
    history.map(n => `<i style="height:${n ? Math.max(3,22*n/max) : 2}px" class="${n?'active':''}"></i>`).join('') + '</span>';
}
function render() {
  const box = $('#list'), active = document.activeElement;
  const old = active.closest('.row')?.dataset.id;
  const rows = APPS.filter(a => {
    if (q && !(a.name+' '+a.exe).toLowerCase().includes(q)) return false;
    const s = stateOf(a);
    return filter === 'all' || filter === s || (filter==='issue' && ['fail','leak','restart'].includes(s));
  });
  if (!rows.some(a=>a.id===sel)) sel = rows[0]?.id ?? null;
  box.replaceChildren();
  if (!rows.length) box.innerHTML = '<div class="empty">' + (APPS.length ?
    '没有匹配的应用，请调整搜索或筛选条件。' : '还没有应用。点击“添加应用”，选择要管理的程序。') + '</div>';
  for (const a of rows) {
    const o = oById(a.outlet), s = stateOf(a);
    const el = document.createElement('div');
    el.className = 'row '+s+(a.id===sel?' sel':'');
    el.dataset.id = a.id;
    el.innerHTML = `<i class="dot"></i>
      <button class="nm" aria-pressed="${a.id===sel}">${appIcon(a)}<span class="app-caption">
      <b>${escapeText(a.name)}</b><i class="mono">${a.webApp ? "官方网页版" : escapeText(a.exe)}${a.procCount?' · '+a.procCount+' 进程':''}</i></span></button>
      <button class="outlet ${o?'':'direct'}" data-out aria-label="${escapeText(a.name)} 选择出口">
      <span class="p mono">${o?o.port:(a.outlet?'失效':'直连')}</span>
      <span class="c">${escapeText(o?.label || (a.outlet?'请重新选择':'不经代理'))}</span>
      <svg class="ico sm cv" viewBox="0 0 14 14"><path d="M3.6 5.4L7 8.8l3.4-3.4"/></svg></button>
      ${trend(a)}<div class="rate">${labels[s]}</div>
      <button class="sw" data-sw aria-label="${escapeText(a.name)} 接管开关"></button>`;
    el.querySelector('.nm').title = a.path;
    toggle(el.querySelector('.sw'), !!o && a.enabled);
    box.appendChild(el);
    if (a.id === old) el.querySelector(active.matches('[data-sw]')?'[data-sw]':active.matches('[data-out]')?'[data-out]':'.nm').focus({preventScroll:true});
  }
  const st = APPS.map(stateOf);
  $('#rdApps').textContent = $('#ctApps').textContent = APPS.length;
  $('#rdLive').textContent = st.filter(s=>s==='live').length;
  $('#rdDirect').textContent = st.filter(s=>s==='direct').length;
  $('#rdIssues').textContent = st.filter(s=>s==='leak'||s==='fail'||s==='restart').length;
  $('#summary').textContent = !master ? '已暂停自动分流，现有连接不变' :
    `${rows.length} 个应用 · ${APPS.filter(a=>a.procCount).length} 个运行中`;
  renderScope();
  kitSync();
}
function renderScope() {
  const a = current();
  $('.scope').hidden = !a;
  $('.body').classList.toggle('has-selection',!!a);
  if (!a) return;
  const o = oById(a.outlet), s = stateOf(a);
  const enabled = master && a.enabled;
  const icon = $('#sIcon'), iconId = JSON.stringify([a.iconKey, a.name]);
  if (icon.dataset.app !== iconId) {
    icon.innerHTML = appIcon(a);
    icon.dataset.app = iconId;
  }
  $('#sName').textContent = a.name;
  $('#sExe').textContent = a.webApp ? '官方网页版' : a.exe;
  $('#sState').className = 'st '+s;
  $('#sText').textContent = labels[s];
  $('#cmdLabel').textContent = enabled && a.generic && !a.command.includes(' -D') ? '程序路径' : '启动命令';
  $('#sCmd').textContent = $('#sCmd').title = a.command;
  $('#kProc').textContent = a.procCount;
  $('#kDown').textContent = a.evidence?.to_port || 0;
  $('#kLeak').textContent = a.evidence?.direct || 0;
  $('#sWhyT').textContent = explain(a,o,s);
  const nodes = [
    a.webApp ? ['应用', 'gemini.google.com', a.nativeCount ? '原生客户端另有 '+a.nativeCount+' 个进程，未接管' : '原生客户端未运行'] :
      ['应用', a.exe, a.procCount ? a.procCount+' 个进程'+(a.helperCount?' · 另计 '+a.helperCount+' 个内嵌浏览器进程':'') : '未运行'],
    ['启动方式', enabled ? a.engine : '直接启动', enabled && o ? o.scheme+'://'+o.useHost+':'+o.usePort : '无代理参数'],
    ['目标出口', enabled ? o?.label || '未找到' : '直连', enabled ? o?.addr || '请重新选择' : '不注入代理']
  ];
  $('#link').innerHTML = nodes.map(([k,v,sub]) =>
    `<div><span>${k}</span><b>${escapeText(v)}</b><small>${escapeText(sub)}</small></div>`).join('');
  $('#link').classList.toggle('verified',s==='live');
  $('#btnLaunch').textContent = a.webApp ? '打开网页版' : a.procCount ? (s==='restart'?'重启并挂载':'重启应用') : enabled ? '启动并挂载' : '直接启动';
  $('#btnLaunch').disabled = (a.webApp ? !a.command : !a.path) || (enabled && (!o?.ok || a.monitorOnly));
  $('#btnKill').hidden = !!a.webApp;
  $('#btnKill').disabled = a.webApp || !a.procCount;
}
function renderOutlets() {
  $('#ctOut').textContent = OUTLETS.length;
  const table = $('#outTbl tbody');
  const focus = document.activeElement;
  const oid = focus.closest('tr')?.dataset.id;
  table.replaceChildren();
  if (!OUTLETS.length) table.innerHTML='<tr><td colspan="5" class="empty">还没有出口。点击“新增出口”填写代理地址。</td></tr>';
  for (const o of OUTLETS) {
    const names=APPS.filter(a=>a.outlet===o.id).map(a=>a.name);
    const probe = probes.get(o.id);
    const tr = table.insertRow();
    tr.dataset.id = o.id;
    const status = !o.tcp?'离线':!o.relayReady?'中转未就绪':!probe?'TCP 可达':probe.http?'探测成功':'探测失败';
    tr.innerHTML = `<td><b>${escapeText(o.label)}</b><small>${escapeText(o.addr)}</small></td>
      <td class="mono">${o.ok && probe?.http ? probe.ms+' ms':'—'}</td>
      <td class="${o.ok && (!probe||probe.http)?'good':'bad'}">${status}</td>
      <td>${escapeText(names.join('、') || '未关联')}</td>
      <td><button class="btn-ghost" data-edit>编辑</button> <button class="btn-ghost" data-remove>删除</button></td>`;
    if (oid===o.id) tr.querySelector(focus.matches('[data-edit]')?'[data-edit]':'[data-remove]').focus({preventScroll:true});
  }
}
function paint(st) {
  APPS.splice(0,APPS.length,...st.apps);
  OUTLETS.splice(0,OUTLETS.length,...st.outlets);
  master = st.ui.master;
  toggle($('#master'), master);
  const external = st.guard === 'external';
  const note = external ? '其他版本正在守护。本版开关仅控制手动启动。退出其他守护后重开即可切换。' :
    st.guard==='stopped' ? '后台守护未启动，仍可手动启动应用。' : '';
  $('#guardNote').hidden=!note;
  $('#guardNote').textContent=note;
  $('#guardText').textContent=note || (st.trayReady ?
    '服务运行中。右击系统托盘图标选“代理启动”，单击图标打开管理窗口。' :
    '后台正在运行，桌面和开始菜单均可打开管理窗口。');
  $('#guardStart').hidden=st.guard!=='stopped';
  $('#master').disabled = false;
  $('#master').title=note||'控制新启动的应用，已有连接保持不变';
  toggle($('#autoStart'), st.ui.autostart);
  $('#autoStart').dataset.other=String(st.ui.otherStartup);
  $('#autoStart').parentElement.querySelector('span').textContent = st.ui.otherStartup ?
    '已注册其他启动命令。开启后将改用当前程序。':'登录 Windows 后启动后台守护';
  $('#interval').value = String(st.ui.probeIntervalMs || 5000);
  $('#appVer').textContent = $('#setVer').textContent = 'v'+st.version;
  const {kernel,tun,systemProxy} = st.env;
  const values = [[kernel?.replace(/\.exe$/i,'')||'未检测到',kernel?'ok':'off'],
    [tun?'已启用':'未启用',tun?'err':'off'],[systemProxy?'开启':'关闭',systemProxy?'err':'off']];
  document.querySelectorAll('.gauge').forEach((el,i)=>{
    el.querySelector('b').textContent=values[i][0];
    el.className='gauge '+values[i][1];
  });
  for (const a of APPS) {
    const hist = samples.get(a.id)||[];
    samples.set(a.id,[...hist.slice(-11),a.evidence?.to_port||0]);
  }
  renderOutlets();
  render();
}
let requestId=0, timer;
async function pull() {
  const id=++requestId;
  clearTimeout(timer);
  let delay=5000;
  try {
    const st=await api('state');
    if (id!==requestId) return;
    paint(st);
    delay=Number($('#interval').value)||5000;
    if (!document.body.dataset.ready) log('已连接本地服务');
    $('#problem').hidden=true;
    $('.win').inert=!!$('.upd-mask.on');
  } catch (e) {
    if (id!==requestId) return;
    $('#problem span').textContent='无法刷新应用 · '+e.message;
    $('#problem').hidden=false;
    $('.win').inert=true;
  } finally {
    if (id===requestId) {
      timer=setTimeout(pull,delay);
      if (!document.body.dataset.ready) requestAnimationFrame(()=>requestAnimationFrame(()=>{
        document.body.dataset.ready='1';
        api('ready',{}).catch(()=>{});
      }));
    }
  }
}
async function change(path, body, message) {
  try {
    const result=await api(path,body);
    notice(message||result.message||'已保存');
    await pull();
    return true;
  } catch(e) { notice(e.message,true); await pull(); return false; }
}
const pop=$('#pop');
let pickId;
function closePop(focus=false) {
  pop.classList.remove('on');
  if (focus) [...document.querySelectorAll('.row')].find(r=>r.dataset.id===pickId)?.querySelector('[data-out]').focus();
}
function openPop(button,a) {
  pickId=a.id;
  const items=[{id:'',label:'不经代理',port:'直连'},...OUTLETS];
  $('#popList').innerHTML=items.map(o=>{
    const selected=(a.outlet||'')===o.id;
    return `<button class="it ${selected?'cur':''}" data-pick="${escapeText(o.id)}">
      <span class="p mono">${o.port}</span><span class="n">${escapeText(o.label)}</span>
      <span class="ms">${o.id?(o.ok?'可用':'不可用'):''}</span><span class="ck">${selected?'✓':''}</span></button>`;
  }).join('');
  pop.classList.add('on');
  const r=button.getBoundingClientRect();
  pop.style.left=Math.max(8, Math.min(r.left,innerWidth-pop.offsetWidth-10))+'px';
  pop.style.top=Math.max(8, Math.min(r.bottom+5,innerHeight-pop.offsetHeight-10))+'px';
  (pop.querySelector('.cur')||pop.querySelector('button')).focus();
}
async function setOutlet(appId,outlet) {
  if (await change('outlet',{appId,outlet},'配置已保存，已运行的应用需要重启')) {
    if (outlet) remember('outlet.'+appId,outlet);
  }
}
pop.addEventListener('click',e=>{
  const it=e.target.closest('[data-pick]');
  if (!it) return;
  closePop(true);
  setOutlet(pickId,it.dataset.pick||null);
});
$('#list').addEventListener('click',e=>{
  const row=e.target.closest('.row');
  if (!row) return;
  const a=APPS.find(x=>x.id===row.dataset.id);
  if (e.target.closest('[data-out]')) return openPop(row.querySelector('[data-out]'),a);
  if (e.target.closest('[data-sw]')) {
    const o=oById(pref('outlet.'+a.id,''))||OUTLETS.find(o=>o.ok)||OUTLETS[0];
    if (!a.enabled&&!o) return notice('请先在出口池添加出口',true);
    return setOutlet(a.id,a.enabled?null:o.id);
  }
  sel=a.id;
  render();
});
document.addEventListener('click',e=>{
  if(!e.target.closest('#pop,[data-out]')) closePop();
});
document.addEventListener('keydown',e=>{
  if(e.key==='Escape' && pop.classList.contains('on')) closePop(true);
  if(['Enter',' '].includes(e.key) && e.target.matches('[role="button"]')) {
    e.preventDefault();
    e.target.click();
  }
});
window.addEventListener('resize',()=>closePop());
$('#list').addEventListener('scroll',()=>closePop());
$('#q').addEventListener('input',e=>{q=e.target.value.trim().toLowerCase();render()});
$('#seg').addEventListener('click',e=>{
  const b=e.target.closest('button'); if(!b) return;
  filter=b.dataset.f;
  for(const x of $('#seg').children) {
    x.classList.toggle('act',x===b);
    x.setAttribute('aria-pressed',String(x===b));
  }
  render();
});
function navigate(page) {
  document.querySelectorAll('.nav a').forEach(a=>{
    a.classList.toggle('act',a.dataset.page===page);
    if (a.dataset.page===page) a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  });
  document.querySelectorAll('.page').forEach(p=>p.classList.toggle('act',p.id==='p-'+page));
  $('.body').classList.toggle('apps',page==='apps');
}
document.querySelectorAll('.nav a').forEach(a=>{
  a.tabIndex=0;
  a.setAttribute('role','button');
  a.onclick=()=>navigate(a.dataset.page);
});
const startPage=new URLSearchParams(location.search).get('page');
navigate(['outlets','log','set'].includes(startPage)?startPage:'apps');
$('#master').onclick=()=>change('settings',{master:!master},master?'自动分流已暂停，已有连接不变':'自动分流已开启');
$('#guardStart').onclick=()=>change('service/start',{},'正在启动后台服务');
$('#autoStart').onclick=async()=>{
  const btn=$('#autoStart');
  if (btn.dataset.other==='true' &&
      !await confirmAction('切换开机启动程序？','将用当前 AppProxy 替换现有的开机启动命令。')) return;
  await change('settings',{autostart:!btn.classList.contains('on')});
};
$('#interval').onchange=e=>change('settings',{probeIntervalMs:Number(e.target.value)});
document.documentElement.dataset.theme=pref('theme','light')==='dark'?'dark':'light';
$('#theme').onclick=()=>{
  const h=document.documentElement;
  h.dataset.theme=h.dataset.theme==='dark'?'light':'dark';
  remember('theme',h.dataset.theme);
};
$('#copy').onclick=async()=>{
  try {
    await navigator.clipboard.writeText($('#sCmd').textContent);
    notice('已复制'+$('#cmdLabel').textContent);
  } catch {
    const range=document.createRange();
    range.selectNodeContents($('#sCmd'));
    const selection=getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    notice('已选中命令，请按 Ctrl+C 复制');
  }
};
$('#refresh').onclick=async()=>{
  const btn=$('#refresh');
  btn.disabled=true;
  btn.setAttribute('aria-busy','true');
  try {
    await pull();
    const items=OUTLETS.slice();
    if (!items.length) return notice('尚无出口可探测');
    notice('正在探测 '+items.length+' 个出口…');
    let count=0;
    await Promise.all(items.map(async o=>{
      try {
        const r=await api('probe?id='+encodeURIComponent(o.id));
        if (oById(o.id)?.addr!==o.addr) return;
        probes.set(o.id,r);
        if(r.http) count++;
        log(o.label+' · '+(r.http?r.ms+' ms':r.error||'探测失败'),r.http?'INFO':'WARN');
      } catch(e) { probes.delete(o.id); log(o.label+' · '+e.message,'ERROR'); }
    }));
    await pull();
    notice(`探测完成，${count} / ${items.length} 个出口可访问外网`,count===0);
  } finally {
    btn.disabled=false;
    btn.removeAttribute('aria-busy');
  }
};
$('.act-row').onclick=e=>actOnApp(current(),e.target.closest('button'));
async function actOnApp(a,btn) {
  if (!a||!btn) return;
  const remove=btn.id==='btnRemove', kill=btn.id==='btnKill';
  const action=remove?'移除':kill?'结束':'重启';
  const expectedOutlet=master && a.enabled ? a.outlet : null;
  if ((remove || (a.procCount && !a.webApp)) && !await confirmAction(action+' '+a.name+'？',remove?
      '只从 AppProxy 移除，不卸载应用，也不结束进程。':
      `将结束 ${a.procCount} 个进程，未保存的内容可能丢失。请先保存工作。`)) return;
  const group=$('.act-row');
  group.inert=true;
  const previous=btn.textContent;
  btn.textContent='处理中…';
  group.setAttribute('aria-busy','true');
  try {
    await change(remove?'apps/remove':kill?'kill':'launch',{appId:a.id,pids:a.pids,mainPids:a.mainPids,webApp:!!a.webApp,expectedOutlet},remove?'已移除 '+a.name:null);
  } finally {
    if (btn.textContent==='处理中…') btn.textContent=previous;
    group.inert=false;
    group.removeAttribute('aria-busy');
  }
}
$('#outTbl').onclick=async e=>{
  const tr=e.target.closest('tr');
  const o=oById(tr?.dataset.id);
  if (!o) return;
  if (e.target.closest('[data-edit]')) return window.editOutlet(o);
  if (e.target.closest('[data-remove]') && await confirmAction('删除 '+o.label+'？',
      '关联此出口的应用将改为直连，已运行的进程需要重启。')) {
    if(await change('outlets/remove',{id:o.id},'出口已删除')) probes.delete(o.id);
  }
};
window.pullNow=pull;
kitBoot();
pull();
