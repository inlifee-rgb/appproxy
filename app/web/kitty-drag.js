/* 猫的状态机：窝里 / 乱跳 / 拖拽 / 停驻
 *
 * 设计取舍：
 *   1. 长按 220ms 才进入拖拽 —— 否则"点一下让它恢复跳跃"会被误判成拖拽
 *   2. 拖拽时取消正跑的 WAAPI 动画，否则 transform 会互相打架
 *   3. 松手位置同时判两件事：是否回到窝（吸附半径 90px）、否则停驻在原地
 *   4. 停驻坐标按百分比存 localStorage —— 窗口改尺寸后仍然落在合理位置
 *   5. 猫出去了窝里显示爪印（不是空框），回来时爪印淡出、猫脸淡入
 */
(function () {
  const el = document.getElementById('kitty');
  const nest = document.getElementById('brandNest');
  if (!el || !nest || typeof KIT === 'undefined') return;

  const HOLD_MS = 220;      // 长按阈值
  const SNAP_R = 90;        // 吸附半径
  const KEY = 'appproxy.kitty';

  let state = 'home';       // home | roam | drag | pinned
  let holdTimer = null;
  let dragging = false;
  let grabDX = 0, grabDY = 0;
  let lastX = 0, lastY = 0;
  let moved = false;

  // ---------- 引导条 ----------
  const tip = document.createElement('div');
  tip.className = 'drag-tip';
  document.body.appendChild(tip);
  let tipTimer = null;
  function showTip(html, ms) {
    tip.innerHTML = html;
    tip.classList.add('on');
    clearTimeout(tipTimer);
    if (ms) tipTimer = setTimeout(() => tip.classList.remove('on'), ms);
  }
  function hideTip() { tip.classList.remove('on'); }

  // ---------- 持久化 ----------
  function save() {
    try {
      const rec = { state };
      if (state === 'pinned') {
        rec.x = +(KIT.fx / innerWidth).toFixed(4);
        rec.y = +(KIT.fy / innerHeight).toFixed(4);
        rec.size = KIT.size;
      }
      localStorage.setItem(KEY, JSON.stringify(rec));
    } catch (e) { /* 隐私模式下忽略 */ }
  }
  function load() {
    try { return JSON.parse(localStorage.getItem(KEY) || 'null'); }
    catch (e) { return null; }
  }

  // ---------- 窝 ----------
  function nestRect() { return nest.getBoundingClientRect(); }

  function pulse() {
    nest.classList.remove('pulse');
    void nest.offsetWidth;
    nest.classList.add('pulse');
    setTimeout(() => nest.classList.remove('pulse'), 520);
  }

  /** 进窝：本体隐藏，窝里换成"爪印"（因为猫出去了） */
  function goHome(silent) {
    clearTimeout(KIT.timer);
    KIT.busy = false;
    state = 'home';
    el.classList.remove('dragging', 'pinned');
    el.style.opacity = '0';
    el.style.pointerEvents = 'none';
    nest.classList.remove('empty');      // 猫在窝里 ⇒ logo 显示猫脸
    if (!silent) pulse();
    save();
  }

  /** 出窝：从画里钻出来 */
  function comeOut() {
    clearTimeout(KIT.timer);
    state = 'roam';
    nest.classList.add('empty');         // 猫出去了 ⇒ logo 只留爪印
    pulse();
    el.style.pointerEvents = '';
    KIT.on = true;
    if (KIT.home || KIT.el.style.opacity === '0') {
      const h = kitHomeSpot();
      if (h) { KIT.fx = h.fx; KIT.fy = h.fy; KIT.size = HOME_SIZE; }
      KIT.el.style.opacity = '1';
      // 从小尺寸弹出来
      KIT.el.style.transform = `scale(${(HOME_SIZE * 0.35 / KBASE).toFixed(3)})`;
      requestAnimationFrame(() => {
        KIT.el.style.transform = `scale(${(HOME_SIZE / KBASE).toFixed(3)})`;
      });
    }
    KIT.home = false;
    KIT.el.classList.remove('off');
    // 注意：这里不能调 kitBoot() —— 它第一步就是 kitSetHome(true)，
    // 会把刚放出来的猫又藏回窝里（踩过）。
    kitAuto();
    kitSchedule();
    save();
  }

  // ---------- 拖拽 ----------
  function enterDrag(ev) {
    dragging = true;
    state = 'drag';
    el.classList.add('dragging');
    el.classList.remove('pinned');
    el.getAnimations().forEach(a => { try { a.cancel(); } catch (e) {} });
    KIT.busy = true;
    clearTimeout(KIT.timer);
    kitMode('held');

    const r = el.getBoundingClientRect();
    grabDX = ev.clientX - (r.left + r.width / 2);
    grabDY = ev.clientY - (r.top + r.height / 2);
    lastX = ev.clientX;
    showTip('拖到 <b>左上角</b> 松手，它就一直待在窝里；松手在别处它会待在那里不动');
  }

  function moveTo(cx, cy) {
    const halfW = (el.offsetWidth * (KIT.size / KBASE)) / 2;
    const halfH = (el.offsetHeight * (KIT.size / KBASE)) / 2;
    const x = Math.min(Math.max(cx, halfW), innerWidth - halfW);
    const y = Math.min(Math.max(cy, halfH), innerHeight - halfH);
    KIT.fx = x; KIT.fy = y;
    el.style.left = (x - KFX) + 'px';
    el.style.top = (y - KFY) + 'px';

    const nr = nestRect();
    const near = Math.hypot(cx - (nr.left + nr.width / 2), cy - (nr.top + nr.height / 2)) < SNAP_R;
    nest.classList.toggle('snap', near);
    if (near) showTip('松手 → 它回到窝里，不再出来');
  }

  function endDrag(ev) {
    if (!dragging) return;
    dragging = false;
    el.classList.remove('dragging');
    const nr = nestRect();
    const near = Math.hypot(ev.clientX - (nr.left + nr.width / 2),
                            ev.clientY - (nr.top + nr.height / 2)) < SNAP_R;
    nest.classList.remove('snap');
    hideTip();

    if (near) { goHome(); KIT.busy = false; return; }

    state = 'pinned';
    el.classList.add('pinned');
    KIT.busy = false;
    kitMode('idle');
    save();
  }

  // ---------- 事件 ----------
  el.addEventListener('pointerdown', e => {
    if (state === 'home') return;
    e.preventDefault();
    try { el.setPointerCapture(e.pointerId); } catch (_) {}
    moved = false;
    lastX = e.clientX; lastY = e.clientY;
    clearTimeout(holdTimer);
    holdTimer = setTimeout(() => enterDrag(e), HOLD_MS);
  });

  el.addEventListener('pointermove', e => {
    if (dragging) {
      moveTo(e.clientX - grabDX, e.clientY - grabDY);
      return;
    }
    if (Math.hypot(e.clientX - lastX, e.clientY - lastY) > 6) {
      moved = true;
      clearTimeout(holdTimer);          // 只是移开手指/鼠标，不算长按
    }
  });

  el.addEventListener('pointerup', e => {
    clearTimeout(holdTimer);
    if (dragging) { endDrag(e); return; }
    if (!moved) {
      // 点一下：停驻 → 恢复跳跃；跳跃中 → 它跳一下（原有交互）
      if (state === 'pinned') {
        state = 'roam';
        el.classList.remove('pinned');
        kitBoot(); kitAuto();
        save();
      }
    }
  });

  el.addEventListener('pointercancel', e => {
    clearTimeout(holdTimer);
    if (dragging) endDrag(e);
  });

  // 点窝：猫在家就放出来，在外面就收回去
  nest.addEventListener('click', () => {
    if (state === 'home') comeOut();
    else { goHome(); KIT.busy = false; }
  });
  nest.style.cursor = 'pointer';
  nest.title = '点它让猫出来 / 回去';

  // ---------- 初始化：恢复上次状态 ----------
  setTimeout(() => {
    const rec = load();
    if (rec && rec.state === 'pinned' && typeof rec.x === 'number') {
      state = 'pinned';
      nest.classList.add('empty');         // 猫在外面 ⇒ 爪印
      el.style.opacity = '1';
      el.style.pointerEvents = '';
      KIT.on = true; KIT.home = false;
      KIT.size = rec.size || HOME_SIZE;
      KIT.fx = Math.round(rec.x * innerWidth);
      KIT.fy = Math.round(rec.y * innerHeight);
      el.style.left = (KIT.fx - KFX) + 'px';
      el.style.top = (KIT.fy - KFY) + 'px';
      el.style.transform = `scale(${(KIT.size / KBASE).toFixed(3)})`;
      el.classList.add('pinned');
      kitMode('idle');
    } else if (rec && rec.state === 'home') {
      goHome(true);
    }
  }, 200);


  // 猫自己跳回窝时（kitJump 落到 home 点），状态要跟着同步，
  // 否则会出现"看不见但还能点"的幽灵猫
  setInterval(() => {
    if (dragging || state === 'drag') return;
    const hidden = el.style.opacity === '0';
    if (hidden) {
      nest.classList.remove('empty');            // 猫在窝里 ⇒ 猫脸
      if (state !== 'home') {
        state = 'home';
        el.style.pointerEvents = 'none';
        el.classList.remove('pinned');
        save();
      }
    } else {
      nest.classList.add('empty');               // 猫在外面 ⇒ 爪印
      if (state === 'home') { state = 'roam'; el.style.pointerEvents = ''; }
    }
  }, 300);

  // ?kit=out / ?kit=home 可直接控制，方便截图与调试
  const q = new URLSearchParams(location.search).get('kit');
  if (q === 'out') setTimeout(() => {
    comeOut();
    setTimeout(() => {          // 钉住不跳，便于确认"猫在外 + logo 是爪印"这一组状态
      clearTimeout(KIT.timer); KIT.busy = true;
      kitPlace(Math.round(innerWidth * 0.5), Math.round(innerHeight * 0.6), 120);
    }, 500);
  }, 250);
  else if (q === 'home') setTimeout(() => goHome(true), 250);
  else if (q === 'pin') setTimeout(() => {
    state = 'pinned'; nest.classList.add('empty');
    el.style.opacity = '1'; el.style.pointerEvents = '';
    KIT.on = true; KIT.home = false; KIT.busy = true;
    kitPlace(Math.round(innerWidth * 0.42), Math.round(innerHeight * 0.62), 120);
    el.classList.add('pinned'); kitMode('idle');
  }, 250);

  window.KIT_STATE = () => state;
})();
