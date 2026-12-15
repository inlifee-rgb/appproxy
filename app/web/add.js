/* AppProxy · 添加应用弹层
 *
 * 设计取舍：
 *   1. 默认列"正在运行的程序" —— 想给某软件挂代理时，它一般正开着，
 *      不需要用户去安装目录里翻 exe。
 *   2. 第二段列"已安装"（读注册表 Uninstall），覆盖没开着的程序。
 *   3. 点一下就加，不要"确定/取消"两步 —— 加错了列表里一点就删。
 *   4. 已经加过的置灰并标"已添加"，避免重复。
 */
(function () {
  const hasApi = location.protocol === 'http:' || location.protocol === 'https:';
  if (!hasApi) return;

  const btn = document.createElement('button');
  btn.className = 'addbtn';
  btn.innerHTML = '<svg class="ico" viewBox="0 0 14 14" style="width:12px;height:12px"><path d="M7 2.6v8.8M2.6 7h8.8"/></svg> 添加应用';

  const pop = document.createElement('div');
  pop.className = 'addpop';
  pop.innerHTML = `
    <div class="ap-hd">
      <input aria-label="搜索可添加程序" class="ap-q" placeholder="搜索程序名或 exe…">
      <span class="ap-esc">Esc</span>
    </div>
    <div class="ap-default"></div>
    <div class="ap-list"></div>
    <div class="ap-ft">
      <span class="ap-note">列表里没有？输入 exe 完整路径后按回车添加</span>
      <div class="ap-line"><input aria-label="手动输入 exe 路径，按回车添加" class="ap-path" placeholder="C:\\Program Files\\App\\app.exe">
      <button class="ap-go ap-manual">添加并挂载</button></div>
      <div class="ap-error" role="alert"></div>
    </div>`;

  const style = document.createElement('style');
  style.textContent = `
  .addbtn{justify-self:end;justify-content:center;height:32px;display:flex;align-items:center;gap:6px;padding:0 11px;
    border:1px solid var(--line);border-radius:3px;background:var(--panel);
    color:var(--txt-2);font-size:12px;cursor:pointer;white-space:nowrap;flex:none}
  .addbtn:hover{border-color:var(--sig-line);color:var(--sig)}
  .addpop{position:fixed;z-index:60;width:min(510px,94vw);max-height:min(520px,78vh);display:none;
    border:1px solid var(--line-2);border-radius:4px;background:var(--panel);
    box-shadow:var(--shadow);overflow:hidden;flex-direction:column}
  .addpop.on{display:flex}
  .ap-hd{display:flex;align-items:center;gap:8px;padding:10px 12px;border-bottom:1px solid var(--line)}
  .ap-q{flex:1;height:30px;padding:0 10px;border:1px solid var(--line);border-radius:3px;
    background:var(--panel-2);color:var(--txt);font-size:12.5px;outline:none}
  .ap-q:focus{border-color:var(--sig-line)}
  .ap-esc{font-size:10px;color:var(--txt-3);border:1px solid var(--line-2);border-radius:2px;padding:1px 4px}
  .ap-default{padding:7px 12px;font-size:12px;color:var(--txt-2);overflow-wrap:anywhere}
  .ap-list{overflow:auto;max-height:340px}
  .ap-grp{padding:9px 12px 5px;font-size:10.5px;letter-spacing:.09em;text-transform:uppercase;
    color:var(--txt-3);font-weight:600;background:var(--panel-2);position:sticky;top:0;z-index:1}
  .ap-line{display:flex;align-items:center;gap:6px;padding-right:10px}
  .ap-ft .ap-line{padding:0}
  .ap-go{flex:none;height:30px;padding:0 8px;font-size:11px;color:var(--panel);border:1px solid var(--sig);border-radius:4px;background:var(--sig);cursor:pointer}
  .ap-go:hover,.ap-go:focus-visible{border-color:var(--sig-2);background:var(--sig-2)}
  .ap-it{flex:1;min-width:0;display:grid;grid-template-columns:24px minmax(0,1fr) auto auto;gap:9px;align-items:center;
    height:44px;padding:0 12px;cursor:pointer;border-bottom:1px solid var(--line)}
  .ap-error{color:var(--bad);margin-top:4px;overflow-wrap:anywhere}
  .ap-it{border:0;background:var(--panel);text-align:left;width:100%}
  .ap-it:last-child{border-bottom:0}
  .ap-it:hover{background:var(--panel-2)}
  .ap-it .app-icon{--size:24px}
  .ap-it .n{font-size:12.5px;color:var(--txt);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .ap-it .e{font-size:10.5px;color:var(--txt-3);margin-top:1px;
    white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .ap-it .p{font-size:10.5px;color:var(--txt-3)}
  .ap-it .act{font-size:11px;color:var(--sig);text-align:right}
  @media(max-width:460px){.ap-it .p{display:none}.ap-it{grid-template-columns:24px minmax(0,1fr) auto}}
  .ap-it.hij .act{color:var(--txt-3)}
  .ap-ft{padding:9px 12px;border-top:1px solid var(--line);background:var(--panel-2)}
  .ap-note{display:block;font-size:10.5px;color:var(--txt-3);margin-bottom:6px}
  .ap-path{width:100%;height:28px;padding:0 9px;border:1px solid var(--line);border-radius:3px;
    background:var(--panel);color:var(--txt);font-size:11.5px;outline:none;
    font-family:"Cascadia Mono",Consolas,monospace}
  .ap-path:focus{border-color:var(--sig-line)}
  .ap-empty{padding:26px 12px;text-align:center;color:var(--txt-3);font-size:12px}`;
  document.head.appendChild(style);

  function mount() {
    const head = document.querySelector('#p-apps .head');
    if (head && !document.querySelector('.addbtn')) {
      const sp = head.querySelector('.sp');
      if (sp) sp.insertAdjacentElement('afterend', btn);
      else head.appendChild(btn);
    }
    if (!pop.parentNode) document.body.appendChild(pop);
  }

  let data = { running: [], installed: [] };
  let q = '';

  async function load() {
    data = {running:[], installed:[]};
    pop.querySelector('.ap-list').textContent='正在查找应用…';
    try { data=await api('candidates'); render(); }
    catch (e) { pop.querySelector('.ap-list').textContent=e.message; }
  }

  function row(x) {
    const hij = x.engine_key === 'hijack';
    const quick = !hij && master && OUTLETS.some(o=>o.ok);
    return `<div class="ap-line"><button class="ap-it${hij ? ' hij' : ''}" data-add="${encodeURIComponent(x.path)}"
      data-name="${encodeURIComponent(x.name)}">
      ${appIcon(x,true)}<div>
        <div class="n">${escapeText(x.name)}</div>
        <div class="e mono">${escapeText(x.exe)}${x.procs ? ' · ' + x.procs + ' 进程' : ''}</div>
      </div>
      <div class="p">${escapeText(x.engine)}</div>
      <div class="act">${hij ? '仅检测' : quick ? '仅添加' : '添加'}</div>
    </button>
    ${quick ? '<button class="ap-go" aria-label="添加并挂载 '+escapeText(x.name)+'">添加并挂载</button>' : ''}
    </div>`;
  }

  function render() {
    const kw = q.trim().toLowerCase();
    const f = (arr) => arr.filter(x => !kw || x.name.toLowerCase().includes(kw) || x.exe.toLowerCase().includes(kw));
    const run = f(data.running);
    const paths=new Set(run.map(x=>x.path.toLowerCase()));
    const ins = f(data.installed).filter(x=>!paths.has(x.path.toLowerCase()));
    let html = '';
    if (run.length) html += `<div class="ap-grp">正在运行 · ${run.length}</div>` + run.map(x => row(x)).join('');
    if (ins.length) html += `<div class="ap-grp">已安装 · ${ins.length}</div>` + ins.map(x => row(x)).join('');
    if (!html) html = '<div class="ap-empty">没有匹配的程序。试试底部的完整路径。</div>';
    pop.querySelector('.ap-list').innerHTML = html;
  }

  function open() {
    const r = btn.getBoundingClientRect();
    pop.classList.add('on');
    pop.style.left = Math.max(8, Math.min(r.left, innerWidth - pop.offsetWidth - 10)) + 'px';
    pop.style.maxHeight = 'min(520px,calc(100vh - '+Math.max(60,r.bottom+20)+'px))';
    pop.querySelector('.ap-error').textContent='';
    pop.querySelector('.ap-path').value='';
    const outlet=OUTLETS.find(o=>o.ok);
    pop.querySelector('.ap-manual').hidden=!(master && outlet);
    pop.querySelector('.ap-default').textContent=!master ? '自动分流已暂停，添加后不会启动。' :
      outlet ? '默认出口 · '+outlet.label+' ('+outlet.port+')　运行中的应用会先确认重启。' :
      '暂无可用出口。可先添加应用，再到出口池检查代理。';
    pop.style.top = (r.bottom + 6) + 'px';
    pop.querySelector('.ap-q').value = ''; q = '';
    load();
    pop.querySelector('.ap-q').focus();
  }
  function close() { if (pop.classList.contains('on')) { pop.classList.remove('on'); btn.focus({preventScroll:true}); } }

  btn.addEventListener('click', e => { e.stopPropagation(); pop.classList.contains('on') ? close() : open(); });
  document.addEventListener('click', e => { if (!pop.contains(e.target) && e.target !== btn) close(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') close(); });

  pop.addEventListener('input', e => {
    if (e.target.classList.contains('ap-q')) { q = e.target.value; render(); }
  });

  async function add(path,name,launch=false) {
    if (pop.inert) return;
    pop.inert=true;
    try {
      const result = await api('apps/add',{path,name});
      close();
      document.querySelector('#q').value='';
      document.querySelector('#q').dispatchEvent(new Event('input'));
      document.querySelector('#seg button').click();
      sel=result.id;
      await pull();
      const app=APPS.find(a=>a.id===result.id);
      if (!app || current()!==app) return notice('已添加，请刷新查看应用');
      if (!app.enabled) return notice(app.monitorOnly?'已添加，仅检测连接':'已添加，请先选择出口');
      if (!master) return notice('已添加，自动分流已暂停');
      if (!oById(app.outlet)?.ok) return notice('已保存出口，当前不可用，未启动',true);
      if (stateOf(app)==='live') return notice('已添加，已检测到代理连接');
      if (launch && !document.querySelector('#btnLaunch').disabled) {
        await actOnApp(app,document.querySelector('#btnLaunch'));
      } else notice('已添加 · '+oById(app.outlet).label);
    } catch(e) {
      if (pop.classList.contains('on')) pop.querySelector('.ap-error').textContent=e.message;
      else notice(e.message,true);
    } finally { pop.inert=false; }
  }
  pop.addEventListener('click', e => {
    if (e.target.closest('.ap-manual')) return add(pop.querySelector('.ap-path').value.trim(),undefined,true);
    const quick=e.target.closest('.ap-go');
    const it=quick ? quick.parentElement.querySelector('[data-add]') : e.target.closest('[data-add]');
    if (it) add(decodeURIComponent(it.dataset.add),decodeURIComponent(it.dataset.name),!!quick);
  });
  pop.querySelector('.ap-path').addEventListener('keydown',e=>{
    if (e.key==='Enter' && !e.isComposing) add(e.target.value.trim());
  });
  window.addEventListener('resize',close);
  mount();
})();
