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
      <input class="ap-q" placeholder="搜索程序名或 exe…">
      <span class="ap-esc">Esc</span>
    </div>
    <div class="ap-list"></div>
    <div class="ap-ft">
      <span class="ap-note">列表里没有？直接输入 exe 完整路径：</span>
      <input class="ap-path" placeholder="C:\\Program Files\\App\\app.exe">
    </div>`;

  const style = document.createElement('style');
  style.textContent = `
  .addbtn{height:30px;display:flex;align-items:center;gap:6px;padding:0 11px;
    border:1px solid var(--line);border-radius:3px;background:var(--panel);
    color:var(--txt-2);font-size:12px;cursor:pointer;white-space:nowrap;flex:none}
  .addbtn:hover{border-color:var(--sig-line);color:var(--sig)}
  .addpop{position:fixed;z-index:60;width:440px;max-height:520px;display:none;
    border:1px solid var(--line-2);border-radius:4px;background:var(--panel);
    box-shadow:0 18px 48px -14px rgba(0,0,0,.75);overflow:hidden;flex-direction:column}
  .addpop.on{display:flex}
  .ap-hd{display:flex;align-items:center;gap:8px;padding:10px 12px;border-bottom:1px solid var(--line)}
  .ap-q{flex:1;height:30px;padding:0 10px;border:1px solid var(--line);border-radius:3px;
    background:var(--panel-2);color:var(--txt);font-size:12.5px;outline:none}
  .ap-q:focus{border-color:var(--sig-line)}
  .ap-esc{font-size:10px;color:var(--txt-3);border:1px solid var(--line-2);border-radius:2px;padding:1px 4px}
  .ap-list{overflow:auto;max-height:380px}
  .ap-grp{padding:9px 12px 5px;font-size:10.5px;letter-spacing:.09em;text-transform:uppercase;
    color:var(--txt-3);font-weight:600;background:var(--panel-2);position:sticky;top:0;z-index:1}
  .ap-it{display:grid;grid-template-columns:1fr auto 62px;gap:10px;align-items:center;
    height:44px;padding:0 12px;cursor:pointer;border-bottom:1px solid var(--line)}
  .ap-it:last-child{border-bottom:0}
  .ap-it:hover{background:var(--panel-2)}
  .ap-it .n{font-size:12.5px;color:var(--txt);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .ap-it .e{font-size:10.5px;color:var(--txt-3);margin-top:1px;
    white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .ap-it .p{font-size:10.5px;color:var(--txt-3)}
  .ap-it .act{font-size:11px;color:var(--sig);text-align:right}
  .ap-it.done{opacity:.42;cursor:default}
  .ap-it.done .act{color:var(--txt-3)}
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
    const head = document.querySelector('.head');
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
    data = await (await fetch('/api/candidates')).json();
    render();
  }

  function row(x, kind) {
    const hij = x.engine === '需劫持' || x.engine === '劫持引擎';
    return `<div class="ap-it${hij ? ' hij' : ''}" data-add="${encodeURIComponent(x.path)}"
      data-name="${encodeURIComponent(x.name)}">
      <div>
        <div class="n">${x.name}</div>
        <div class="e mono">${x.exe}${x.procs ? ' · ' + x.procs + ' 进程' : ''}</div>
      </div>
      <div class="p">${x.engine}</div>
      <div class="act">${hij ? '需劫持' : '添加'}</div>
    </div>`;
  }

  function render() {
    const kw = q.trim().toLowerCase();
    const f = (arr) => arr.filter(x => !kw || x.name.toLowerCase().includes(kw) || x.exe.toLowerCase().includes(kw));
    const run = f(data.running), ins = f(data.installed);
    let html = '';
    if (run.length) html += `<div class="ap-grp">正在运行 · ${run.length}</div>` + run.map(x => row(x, 'run')).join('');
    if (ins.length) html += `<div class="ap-grp">已安装 · ${ins.length}</div>` + ins.map(x => row(x, 'ins')).join('');
    if (!html) html = '<div class="ap-empty">没有匹配的程序。试试底部的完整路径。</div>';
    pop.querySelector('.ap-list').innerHTML = html;
  }

  function open() {
    const r = btn.getBoundingClientRect();
    pop.classList.add('on');
    pop.style.left = Math.min(r.left, innerWidth - 452) + 'px';
    pop.style.top = (r.bottom + 6) + 'px';
    pop.querySelector('.ap-q').value = ''; q = '';
    load();
    setTimeout(() => pop.querySelector('.ap-q').focus(), 30);
  }
  function close() { pop.classList.remove('on'); }

  btn.addEventListener('click', e => { e.stopPropagation(); pop.classList.contains('on') ? close() : open(); });
  document.addEventListener('click', e => { if (!pop.contains(e.target) && e.target !== btn) close(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') close(); });

  pop.addEventListener('input', e => {
    if (e.target.classList.contains('ap-q')) { q = e.target.value; render(); }
  });

  pop.addEventListener('click', async e => {
    const it = e.target.closest('[data-add]');
    if (!it || it.classList.contains('done')) return;
    const path = decodeURIComponent(it.dataset.add);
    const name = decodeURIComponent(it.dataset.name || '');
    it.classList.add('done');
    it.querySelector('.act').textContent = '已添加';
    const res = await fetch('/api/apps/add', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, name }),
    }).then(r => r.json());
    if (!res.ok) { it.querySelector('.act').textContent = res.message || '失败'; return; }
    if (window.kitMode) kitMode('wag', 1500);
    setTimeout(() => { close(); if (window.pullNow) window.pullNow(); else location.reload(); }, 380);
  });

  pop.querySelector('.ap-path').addEventListener('keydown', async e => {
    if (e.key !== 'Enter') return;
    const path = e.target.value.trim();
    if (!path) return;
    const res = await fetch('/api/apps/add', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path }),
    }).then(r => r.json());
    if (res.ok) { close(); if (window.pullNow) window.pullNow(); else location.reload(); }
    else { e.target.value = ''; e.target.placeholder = res.message || '路径无效'; }
  });

  mount();
  // 页签切换后 header 会重建，兜一次
  new MutationObserver(mount).observe(document.body, { childList: true, subtree: true });
})();
