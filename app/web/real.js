/* AppProxy · 真实数据接管层
 *
 * 只做三件事：
 *   1. 用 /api/state 覆盖界面里的假数据（APPS / OUTLETS / 顶栏三项事实）
 *   2. 把交互（换出口、开关、启动、刷新）打到后端
 *   3. 保持界面结构不变——设计稿的渲染逻辑一行不动
 *
 * 没有后端（直接在浏览器打开设计稿）时静默降级为假数据，不报错。
 */
(function () {
  // 只要是通过本地服务打开（http）就认为有后端；失败会静默降级，不报错
  const hasApi = location.protocol === 'http:' || location.protocol === 'https:';

  const api = async (path, body) => {
    const r = await fetch(path, body ? {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    } : undefined);
    return r.json();
  };

  /* ---------- 顶栏三项事实：一直可见，且必须是真值 ---------- */
  const GAUGES = [
    { key: 'kernel', label: '内核' },
    { key: 'tun', label: 'TUN' },
    { key: 'systemProxy', label: '系统代理' },
  ];

  function paintEnv(env) {
    const els = [...document.querySelectorAll('.top .gauge')];
    if (els.length < 3) return;
    // 内核
    const k = els[0];
    k.className = 'gauge ok';
    k.querySelector('b').textContent = env.kernel ? env.kernel.replace('.exe', '') : '未检测到';
    // TUN / 系统代理：这两个"关闭"才是我们要的状态
    const tun = els[1];
    tun.className = 'gauge ' + (env.tun ? 'err' : 'off');
    tun.querySelector('b').textContent = env.tun ? '已启用' : '未启用';
    const sp = els[2];
    sp.className = 'gauge ' + (env.systemProxy ? 'err' : 'off');
    sp.querySelector('b').textContent = env.systemProxy ? '开启' : '关闭';
  }

  /* ---------- 状态拉取 ---------- */
  let lastSel = null;

  async function pull() {
    let st;
    try { st = await api('/api/state'); } catch (e) { return; }
    if (!st || !st.apps) return;

    OUTLETS.length = 0;
    st.outlets.forEach(o => OUTLETS.push({
      id: o.id, port: o.port, label: o.label,
      short: o.short || o.label, node: o.node,
      ms: o.ms == null ? null : o.ms, tcp: o.tcp,
    }));

    APPS.length = 0;
    st.apps.forEach(a => {
      if (!hist[a.id]) hist[a.id] = new Array(24).fill(0);
      APPS.push({
        id: a.id, name: a.name, exe: a.exe,
        procs: a.procCount,
        outlet: a.outlet || 'direct',
        on: !!a.outlet && a.enabled,
        running: a.procCount > 0,
        engine: a.engine,
        hijack: a.engine === '劫持引擎',
        up: 0, down: 0,
        ev: a.evidence, real: true,
        path: a.path, command: a.command,
      });
    });

    const ver = document.getElementById('appVer');
    if (ver && st.version) ver.textContent = 'v' + st.version;
    paintEnv(st.env || {});
    renderOutlets();
    render();
  }

  /* ---------- 交互打到后端 ---------- */
  async function setOutlet(appId, outletId) {
    await api('/api/outlet', { appId, outlet: outletId === 'direct' ? null : outletId });
    await pull();
  }

  /* 出口弹层的点击：原逻辑已改内存，这里补一次持久化 */
  const pop = document.getElementById('pop');
  if (pop) {
    pop.addEventListener('click', ev => {
      const it = ev.target.closest('[data-pick]');
      if (!it) return;
      const [appId, oid] = it.dataset.pick.split('|');
      setOutlet(appId, oid);
    }, true);
  }

  /* 行内开关 */
  const list = document.getElementById('list');
  if (list) {
    list.addEventListener('click', ev => {
      const sw = ev.target.closest('[data-sw]');
      if (!sw) return;
      const appId = sw.dataset.sw;
      const a = APPS.find(x => x.id === appId);
      if (!a) return;
      const next = a.outlet === 'direct' || !a.on ? 'follow' : 'direct';
      setOutlet(appId, next);
    }, true);
  }

  /* 刷新 = 真实探测每个出口（TCP + 经代理取出口 IP + 延迟） */
  const btnRefresh = document.getElementById('refresh');
  if (btnRefresh) {
    btnRefresh.addEventListener('click', async () => {
      kitMode('busy', 2200);
      for (const o of OUTLETS) {
        try {
          const pr = await api('/api/probe?port=' + o.port);
          o.tcp = pr.tcp; o.ms = pr.ms; o.http = pr.http;
          o.egress = pr.egress_ip || null; o.err = pr.error || null;
        } catch (e) { /* 单个出口失败不影响其他 */ }
      }
      renderOutlets();
      render();
    }, true);
  }

  /* ---------- 证据区：启动并挂载 / 结束进程 ---------- */
  function ensureActions() {
    const ev = document.querySelector('.ev');
    if (!ev || ev.querySelector('.act-row')) return;
    const row = document.createElement('div');
    row.className = 'act-row';
    row.style.cssText = 'display:flex;gap:8px;margin-top:10px';
    row.innerHTML = `
      <button class="btn-primary" id="btnLaunch">启动并挂载</button>
      <button class="btn-ghost" id="btnKill">结束进程</button>
      <button class="btn-ghost" id="btnRemove" title="从列表移除（不会卸载程序）">移除</button>`;
    ev.appendChild(row);

    row.querySelector('#btnLaunch').addEventListener('click', async () => {
      const a = APPS.find(x => x.id === sel);
      if (!a) return;
      const btn = row.querySelector('#btnLaunch');
      btn.disabled = true; btn.textContent = '启动中…';
      kitMode('busy', 4000);
      const res = await api('/api/launch', {
        appId: a.id, outlet: a.outlet === 'direct' ? null : a.outlet,
      });
      btn.disabled = false; btn.textContent = '启动并挂载';
      if (res && res.ok){ kitMode('love', 2000); }
      await pull();
      pushLog(res);
    });

    row.querySelector('#btnKill').addEventListener('click', async () => {
      const a = APPS.find(x => x.id === sel);
      if (!a) return;
      await api('/api/kill', { appId: a.id });
      await pull();
    });

    row.querySelector('#btnRemove').addEventListener('click', async e => {
      const a = APPS.find(x => x.id === sel);
      if (!a) return;
      const btn = e.currentTarget;
      if (btn.dataset.arm !== '1') {           // 两段式：点两次才删，防误触
        btn.dataset.arm = '1';
        btn.textContent = '确认移除？';
        btn.style.color = 'var(--bad)';
        setTimeout(() => {
          if (btn.dataset.arm !== '1') return;
          btn.dataset.arm = '';
          btn.textContent = '移除';
          btn.style.color = '';
        }, 3000);
        return;
      }
      await api('/api/apps/remove', { appId: a.id });
      await pull();
    });
  }

  /* ---------- 日志：真实动作写进链路日志 ---------- */
  const logs = [];
  function pushLog(res) {
    if (!res) return;
    const t = new Date().toTimeString().slice(0, 8);
    logs.unshift([t, res.ok ? 'INFO' : 'ERROR',
      (res.ok ? '已拉起 · ' : '失败 · ') + (res.message || '') +
      (res.command ? ' · ' + res.command.slice(0, 90) : '')]);
    const box = document.getElementById('log');
    if (box) {
      box.innerHTML = logs.map(l =>
        `<div><span class="ts">${l[0]}</span><span class="lv ${l[1]}">${l[1]}</span><span class="m">${l[2]}</span></div>`
      ).join('') + box.innerHTML;
    }
    const ct = document.getElementById('ctLog');
    if (ct) ct.textContent = String(logs.length + 12);
  }

  /* ---------- 启动 ---------- */
  if (!hasApi) { console.info('[AppProxy] 无后端，使用设计稿假数据'); return; }

  const style = document.createElement('style');
  style.textContent = `
  .btn-primary{height:30px;padding:0 14px;border:1px solid var(--sig-line);border-radius:3px;
    background:var(--sig-dim);color:var(--sig);font-size:12px;font-weight:600;cursor:pointer}
  .btn-primary:hover{background:var(--sig);color:var(--bg)}
  .btn-primary:disabled{opacity:.5;cursor:default}
  .btn-ghost{height:30px;padding:0 12px;border:1px solid var(--line);border-radius:3px;
    background:transparent;color:var(--txt-2);font-size:12px;cursor:pointer}
  .btn-ghost:hover{border-color:var(--line-2);color:var(--txt)}`;
  document.head.appendChild(style);

  window.pullNow = pull;   // 供 add.js 添加后立即可见
  pull().then(() => { ensureActions(); setInterval(pull, 5000); });
})();
