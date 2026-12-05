/* 猫爪印水印 · v2
 *
 * 第一版失败原因（已修）：
 *   1. 36px 太小，四个趾垫和掌垫糊成一团 ⇒ 看着像咖啡渍，不像爪
 *   2. 颜色偏灰褐 + 透明度 0.06 ⇒ 像脏点，不像图案
 *   3. 42 个铺满 ⇒ 机械平铺感明显
 *
 * v2：
 *   - 尺寸 44–64px，数量 25 个，疏密有落差
 *   - 趾垫改为独立圆形、间距拉开，掌垫做成圆胖心形 ⇒ 一眼认得出是爪
 *   - 淡珊瑚粉（浅色）/ 琥珀（深色），透明度 0.14–0.22 ⇒ 是图案而不是污渍
 *   - 抖动网格 + 随机角度，去掉"加深几颗"（那是脏感的来源）
 */
(function () {
  const host = document.getElementById('paws');
  if (!host) return;

  const PAW = `
    <svg viewBox="-14 -14 28 28" aria-hidden="true">
      <path d="M0 3.4c-3.1 0-6-1.1-6-4.2 0-2.5 2.2-4.3 4.6-3.6C-.5-5 .5-5 1.4-4.4c2.4-.7 4.6 1.1 4.6 3.6 0 3.1-2.9 4.2-6 4.2z"/>
      <circle cx="-6.8" cy="-4.1" r="2.15"/>
      <circle cx="-2.3" cy="-7.3" r="2.15"/>
      <circle cx="2.3" cy="-7.3" r="2.15"/>
      <circle cx="6.8" cy="-4.1" r="2.15"/>
    </svg>`;

  const COLS = 6, ROWS = 5;                     // 30 个，铺满但不密集
  const cellW = 100 / COLS, cellH = 100 / ROWS;
  let html = '';

  for (let r = 0; r < ROWS; r++) {
    for (let c = 0; c < COLS; c++) {
      const jx = (Math.random() - 0.5) * cellW * 0.9;
      const jy = (Math.random() - 0.5) * cellH * 0.9;
      const x = (c + 0.5) * cellW + jx;
      const y = (r + 0.5) * cellH + jy;
      if (x < -6 || x > 106 || y < -6 || y > 106) continue;

      const size = 38 + Math.random() * 22;      // 38–60px
      const rot = Math.random() * 360;
      const op = 0.12 + Math.random() * 0.08;    // 0.12–0.20

      html += `<span class="paw" style="left:${x.toFixed(2)}%;top:${y.toFixed(2)}%;
        width:${size.toFixed(0)}px;height:${size.toFixed(0)}px;
        transform:translate(-50%,-50%) rotate(${rot.toFixed(0)}deg);
        opacity:${op.toFixed(3)}">${PAW}</span>`;
    }
  }
  host.innerHTML = html;
})();
