/* AppProxy · 新增出口
 *
 * 支持两类出口：
 *   1. 本机端口（Clash / v2rayN 等）—— 现在的自动发现就是这类
 *   2. 远程代理（住宅代理 / 机房代理）—— 填地址、端口、类型，可选账号密码
 *
 * 带账号密码的出口不能直接塞进 --proxy-server（Chromium 会丢掉 userinfo），
 * 后端会自动起一个本地中转（127.0.0.1:212xx）并注入 Proxy-Authorization，
 * 所以界面要说明"已自动启用本地中转"，否则用户会以为填的密码没生效。
 */
(function () {
  const hasApi = location.protocol === 'http:' || location.protocol === 'https:';
  if (!hasApi) return;

  const btn = [...document.querySelectorAll('#p-outlets button')]
    .find(b => (b.textContent || '').includes('新增出口'));
  if (!btn) return;

  const mask = document.createElement('dialog');
  mask.className = 'op-mask';
  mask.innerHTML = `
    <div class="op-card">
      <div class="op-hd"><span>新增出口</span><span class="kbd" id="opClose" role="button" tabindex="0">Esc</span></div>
      <div class="op-body">
        <label class="op-row">
          <span>类型</span>
          <div class="op-seg" id="opType">
            <button data-t="http" class="act">HTTP</button>
            <button data-t="socks5">SOCKS5</button>
          </div>
        </label>
        <label class="op-row">
          <span>地址</span>
          <input id="opHost" placeholder="127.0.0.1 或 gate.example.com" spellcheck="false">
        </label>
        <label class="op-row">
          <span>端口</span>
          <input id="opPort" placeholder="7897" inputmode="numeric" spellcheck="false">
        </label>
        <label class="op-row">
          <span>备注</span>
          <input id="opLabel" placeholder="住宅代理 · 美国（选填）" spellcheck="false">
        </label>
        <div class="op-sub">账号密码（选填 · 住宅代理通常需要）</div>
        <label class="op-row">
          <span>用户名</span>
          <input id="opUser" autocomplete="off" spellcheck="false">
        </label>
        <label class="op-row">
          <span>密码</span>
          <input id="opPass" type="password" autocomplete="new-password">
        </label>
        <div class="op-hint" id="opHint"></div>
      </div>
      <div class="op-ft">
        <span class="op-note">带账号密码时会自动启用本地中转（应用连本机，中转补认证）</span>
        <button class="btn-ghost" id="opCancel">取消</button>
        <button class="btn-primary" id="opOk">添加</button>
      </div>
    </div>`;

  const style = document.createElement('style');
  style.textContent = `
  .op-mask{position:fixed;inset:0;padding:0;border:0;display:none;place-items:center;
    background:transparent}
  .op-mask.on{display:grid}
  .op-card{width:min(430px,92vw);max-height:86vh;display:flex;flex-direction:column;overflow:hidden;
    background:var(--panel);border:1px solid var(--line-2);border-radius:5px;
    box-shadow:0 28px 70px -20px rgba(0,0,0,.55)}
  .op-hd{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;
    border-bottom:1px solid var(--line);font-size:12px;font-weight:650;letter-spacing:.04em}
  .op-body{padding:14px 16px;overflow:auto}
  .op-row{display:grid;grid-template-columns:64px 1fr;align-items:center;gap:10px;margin-bottom:9px}
  .op-row>span{font-size:11.5px;color:var(--txt-3)}
  .op-row input{height:30px;padding:0 9px;border:1px solid var(--line);border-radius:3px;
    background:var(--panel-2);color:var(--txt);font-size:12px;outline:none;width:100%}
  .op-row input:focus{border-color:var(--sig-line)}
  .op-seg{display:flex;border:1px solid var(--line);border-radius:3px;overflow:hidden;width:fit-content}
  .op-seg button{height:28px;padding:0 12px;background:var(--panel);border:0;
    border-right:1px solid var(--line);color:var(--txt-2);font-size:11.5px;cursor:pointer}
  .op-seg button:last-child{border-right:0}
  .op-seg button.act{background:var(--panel-3);color:var(--txt);box-shadow:inset 0 -2px 0 var(--sig)}
  .op-sub{margin:14px 0 8px;font-size:10.5px;letter-spacing:.06em;text-transform:uppercase;
    color:var(--txt-3);font-weight:600;border-top:1px solid var(--line);padding-top:10px}
  .op-hint{min-height:16px;font-size:11px;color:var(--bad);margin-top:4px}
  .op-hint.ok{color:var(--ok)}
  .op-ft{display:flex;align-items:center;gap:8px;padding:11px 16px;border-top:1px solid var(--line);
    background:var(--panel-2)}
  .op-note{flex:1;font-size:10.5px;color:var(--txt-3);line-height:1.5}`;
  document.head.appendChild(style);
  document.body.appendChild(mask);

  let editing = null;
  let type = 'http';
  const $ = s => mask.querySelector(s);

  function open(o=null) {
    editing=o;
    mask.showModal();
    mask.classList.add('on');
    $('.op-hd span').textContent=o?'编辑出口':'新增出口';
    $('#opOk').textContent=o?'保存':'添加';
    $('.op-sub').textContent=o?.viaRelay?'留空保留原认证，填写后替换':'认证信息（可选）';
    $('#opHint').textContent = '';
    $('#opHint').className = 'op-hint';
    $('#opHost').value = o?.host || '';
    $('#opPort').value = o?.port || '';
    $('#opLabel').value = o?.label || '';
    $('#opUser').value = '';
    $('#opPass').value = '';
    type = o?.type || 'http';
    mask.querySelectorAll('#opType button').forEach(b =>
      b.classList.toggle('act', b.dataset.t === type));
    setTimeout(() => $('#opHost').focus(), 30);
  }
  function close() {
    mask.classList.remove('on');
    mask.close();
    $('#opUser').value=$('#opPass').value='';
  }
  mask.addEventListener('cancel',e=>{ e.preventDefault(); close(); });
  window.editOutlet=open;

  function fail(msg) {
    const h = $('#opHint');
    h.className = 'op-hint';
    h.textContent = msg;
  }

  async function submit() {
    const host = $('#opHost').value.trim();
    const raw = $('#opPort').value.trim();
    const port = /^[0-9]{1,5}$/.test(raw)?Number(raw):0;
    if (!host) return fail('请填代理地址');
    if (!port || port < 1 || port > 65535) return fail('端口需在 1–65535');

    const okBtn = $('#opOk');
    if (okBtn.disabled) return;
    okBtn.disabled = true;
    okBtn.textContent = '保存中…';
    const body = {type, host, port, label:$('#opLabel').value.trim()};
    if (editing) body.id = editing.id;
    if (!editing?.viaRelay || $('#opUser').value || $('#opPass').value) {
      body.user=$('#opUser').value.trim();
      body.pass=$('#opPass').value;
    }
    try {
      const result = await api(editing?'outlets/update':'outlets/add',body);
      probes.delete(body.id||result.id);
      close();
      await pull();
      notice(body.id?'已更新出口，已有连接需重启应用':'已添加出口');
    } catch(e) { fail(e.message); }
    finally { okBtn.disabled=false; okBtn.textContent=editing?'保存':'添加'; }
  }

  btn.addEventListener('click', e => { e.stopPropagation(); open(); });
  $('#opClose').addEventListener('click', close);
  $('#opCancel').addEventListener('click', close);
  $('#opOk').addEventListener('click', submit);
  mask.querySelectorAll('#opType button').forEach(b => {
    b.addEventListener('click', () => {
      type = b.dataset.t;
      mask.querySelectorAll('#opType button').forEach(x =>
        x.classList.toggle('act', x === b));
    });
  });
  mask.addEventListener('keydown', e => {
    if (e.key === 'Enter' && e.target.tagName==='INPUT' && !e.isComposing) submit();
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && mask.classList.contains('on')) close();
  });
})();
