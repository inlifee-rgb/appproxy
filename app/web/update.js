/* AppProxy · 更新提示
 *
 * 三种状态：
 *   可选更新 —— 「稍后」+「立即更新」
 *   强制更新 —— 只有「立即更新」，且不可关闭（版本低于 min_supported）
 *   已是最新 —— 点版本号时提示
 *
 * 为什么不做静默自动更新：这个工具要接管你的网络出口，
 * 悄悄换掉二进制是不合适的，必须让你看见并同意。
 */
(function () {
  const hasApi = location.protocol === 'http:' || location.protocol === 'https:';
  if (!hasApi) return;

  let state = null;      // 最近一次检查结果
  let mandatory = false;

  const badge = document.createElement('button');
  badge.className = 'upd-badge';
  badge.innerHTML = '<i></i><span>有新版本</span>';
  badge.style.display = 'none';

  const toast = document.createElement('div');
  toast.className = 'upd-toast';

  const mask = document.createElement('div');
  mask.className = 'upd-mask';
  mask.innerHTML = `
    <div class="upd-card">
      <div class="upd-hd">
        <span class="lbl" id="updTitle">发现新版本</span>
        <span class="kbd" id="updClose">Esc</span>
      </div>
      <div class="upd-body">
        <div class="upd-ver" id="updVer"></div>
        <pre class="upd-notes" id="updNotes"></pre>
      </div>
      <div class="upd-ft">
        <span class="upd-hint" id="updHint"></span>
        <button class="btn-ghost" id="updLater">稍后</button>
        <button class="btn-primary" id="updNow">立即更新</button>
      </div>
    </div>`;

  const style = document.createElement('style');
  style.textContent = `
  .upd-badge{display:flex;align-items:center;gap:6px;height:26px;padding:0 10px;margin-left:2px;
    border:1px solid var(--sig-line);border-radius:3px;background:var(--sig-dim);
    color:var(--sig);font-size:11px;font-weight:600;cursor:pointer;white-space:nowrap}
  .upd-badge:hover{background:var(--sig);color:var(--panel)}
  .upd-toast{position:fixed;left:50%;bottom:28px;transform:translate(-50%,14px);z-index:300;
    padding:8px 16px;border-radius:3px;background:var(--panel-2);border:1px solid var(--line-2);
    color:var(--txt);font-size:12px;box-shadow:var(--shadow);opacity:0;pointer-events:none;
    transition:opacity .18s,transform .18s}
  .upd-toast.on{opacity:1;transform:translate(-50%,0)}
  .upd-toast.warn{border-color:var(--bad);color:var(--bad)}
  .upd-badge i{width:6px;height:6px;border-radius:50%;background:currentColor;flex:none;
    animation:updPulse 1.6s ease-in-out infinite}
  @keyframes updPulse{0%,100%{opacity:1}50%{opacity:.35}}
  .upd-mask{position:fixed;inset:0;z-index:200;display:none;place-items:center;
    background:rgba(12,16,20,.42);backdrop-filter:blur(2px)}
  .upd-mask.on{display:grid}
  .upd-card{width:460px;max-height:74vh;display:flex;flex-direction:column;
    background:var(--panel);border:1px solid var(--line-2);border-radius:6px;
    box-shadow:0 28px 70px -20px rgba(0,0,0,.55);overflow:hidden}
  .upd-hd{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;
    border-bottom:1px solid var(--line)}
  .upd-hd .lbl{font-size:12px;font-weight:650;letter-spacing:.04em;color:var(--txt)}
  .upd-body{padding:16px;overflow:auto}
  .upd-ver{font-size:13px;color:var(--txt-2);margin-bottom:10px}
  .upd-ver b{color:var(--sig);font-size:15px}
  .upd-notes{font:11.5px/1.6 "Cascadia Mono",Consolas,monospace;color:var(--txt-2);
    white-space:pre-wrap;word-break:break-word;margin:0;padding:12px;
    background:var(--panel-2);border:1px solid var(--line);border-radius:3px;max-height:34vh;overflow:auto}
  .upd-ft{display:flex;align-items:center;gap:8px;padding:12px 16px;border-top:1px solid var(--line);
    background:var(--panel-2)}
  .upd-hint{flex:1;font-size:11px;color:var(--txt-3)}
  .upd-hint.warn{color:var(--bad)}
  .btn-primary{height:30px;padding:0 14px;border:1px solid var(--sig-line);border-radius:3px;
    background:var(--sig-dim);color:var(--sig);font-size:12px;font-weight:600;cursor:pointer}
  .btn-primary:hover{background:var(--sig);color:var(--bg)}
  .btn-primary:disabled{opacity:.55;cursor:default}
  .btn-ghost{height:30px;padding:0 12px;border:1px solid var(--line);border-radius:3px;
    background:transparent;color:var(--txt-2);font-size:12px;cursor:pointer}
  .btn-ghost:hover{border-color:var(--line-2);color:var(--txt)}`;
  document.head.appendChild(style);
  document.body.appendChild(mask);

  // 极简 markdown：GitHub 的发布说明是 markdown，直接扔进 <pre> 会露符号
  function md(text) {
    const esc = (text || '').replace(/[&<>]/g,
      c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
    return esc
      .replace(/^#{1,6}\s*(.+)$/gm,
        '<b style="color:var(--txt)">$1</b>')
      .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
      .replace(/`([^`]+)`/g,
        '<code style="background:var(--panel-3);padding:0 3px;border-radius:2px">$1</code>')
      .replace(/^-\s/gm, '· ');
  }

  function tip(text, warn) {
    toast.textContent = text;
    toast.className = 'upd-toast on' + (warn ? ' warn' : '');
    clearTimeout(tip._t);
    tip._t = setTimeout(() => { toast.className = 'upd-toast'; }, 2600);
  }

  function bindSettings() {
    const b = document.getElementById('setCheck');
    if (b && !b.dataset.bound) {
      b.dataset.bound = '1';
      b.addEventListener('click', () => poll(true));
    }
    const sv = document.getElementById('setVer');
    const av = document.getElementById('appVer');
    if (sv && av) sv.textContent = av.textContent;
  }

  function bindVersion() {
    const v = document.getElementById('appVer');
    if (!v || v.dataset.bound) return;
    v.dataset.bound = '1';
    v.style.cursor = 'pointer';
    v.title = '点击检查更新';
    v.addEventListener('click', e => {
      e.stopPropagation();
      poll(true);
    });
  }

  function mount() {
    bindVersion();
    bindSettings();
    const top = document.querySelector('.top');
    if (top && !top.querySelector('.upd-badge') && badge.parentNode !== top) {
      const anchor = top.querySelector('.master') || top.lastElementChild;
      if (anchor) anchor.insertAdjacentElement('beforebegin', badge);
      else top.appendChild(badge);
    }
  }

  function show(s) {
    state = s;
    mandatory = !!s.mandatory;
    document.getElementById('updVer').innerHTML =
      `当前 <b>v${s.current}</b> → 最新 <b>v${s.latest}</b>`;
    document.getElementById('updNotes').innerHTML = s.notes
      ? md(s.notes) : '（这个版本没有填写更新说明）';
    document.getElementById('updTitle').textContent =
      mandatory ? '需要强制更新' : '发现新版本';
    document.getElementById('updLater').style.display = mandatory ? 'none' : '';
    document.getElementById('updClose').style.display = mandatory ? 'none' : '';
    const hint = document.getElementById('updHint');
    hint.className = 'upd-hint' + (mandatory ? ' warn' : '');
    hint.textContent = mandatory
      ? '当前版本低于最低支持版本，必须更新后才能继续使用。'
      : '';
    mask.classList.add('on');
  }

  function close() {
    if (mandatory) return;
    mask.classList.remove('on');
  }

  async function doUpdate() {
    const btn = document.getElementById('updNow');
    if (!state || !state.url) {
      const hint = document.getElementById('updHint');
      hint.className = 'upd-hint warn';
      hint.textContent = '这个 Release 没有可下载的 exe，请手动到 Releases 页面下载。';
      return;
    }
    btn.disabled = true;
    btn.textContent = '下载中…';
    const hint = document.getElementById('updHint');
    hint.className = 'upd-hint';
    hint.textContent = '正在下载，完成后会自动重启。';
    try {
      const res = await fetch('/api/update/apply', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: state.url }),
      }).then(r => r.json());
      if (!res.ok) {
        btn.disabled = false; btn.textContent = '重试';
        hint.className = 'upd-hint warn';
        hint.textContent = res.message || '更新失败';
      } else {
        btn.textContent = '重启中…';
        hint.textContent = 'AppProxy 正在重启，稍后会自动回来。';
      }
    } catch (e) {
      btn.disabled = false; btn.textContent = '重试';
      hint.className = 'upd-hint warn';
      hint.textContent = '无法连接本地服务';
    }
  }

  badge.addEventListener('click', () => { if (state) show(state); });
  document.getElementById('updLater').addEventListener('click', close);
  document.getElementById('updClose').addEventListener('click', close);
  document.getElementById('updNow').addEventListener('click', doUpdate);
  document.addEventListener('keydown', e => { if (e.key === 'Escape') close(); });

  async function poll(manual) {
    if (manual) tip('正在检查更新…');
    try {
      const r = await fetch('/api/update').then(x => x.json());
      if (!r) return;
      if (manual && r.error && !r.hasUpdate) {
        tip('检查失败：' + r.error, true);
        return;
      }
      if (manual && !r.hasUpdate) {
        tip(`已是最新版本 v${r.current}`);
        return;
      }
      if (r.hasUpdate) {
        if (manual) { show(r); }
        badge.style.display = '';
        badge.querySelector('span').textContent = r.mandatory
          ? `必须更新 v${r.latest}` : `有新版本 v${r.latest}`;
        mount();
        if (r.mandatory) { show(r); return; }   // 强制：直接弹，不给关
      } else {
        badge.style.display = 'none';
      }
    } catch (e) { /* 检查失败就安静 */ }
  }

  mount();
  // 启动后 4 秒查一次，之后每 6 小时一次
  document.body.appendChild(toast);
  if (new URLSearchParams(location.search).get('check')) setTimeout(() => poll(true), 900);
  setTimeout(() => poll(false), 4000);
  setInterval(() => poll(false), 6 * 3600 * 1000);
  new MutationObserver(mount).observe(document.body, { childList: true, subtree: true });
})();
