// Анімації інтерфейсу — мінімалістичні ванільні порти з React Bits (reactbits.dev),
// у тій самій манері, що й у проєкті AIBridge: короткі (0.2–0.3 с) появи з легким зсувом,
// ледь помітна пляма світла на картках, іскри лише на одній-двох ключових кнопках.
// Спільний файл для ПК (ui/renderer) і телефона (копіюється npm run build:android).
// Без залежностей; при prefers-reduced-motion усе вмикається миттєво, без руху.
(() => {
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const EASE = 'cubic-bezier(0.22, 1, 0.36, 1)';
  const easeOut = (t) => 1 - Math.pow(1 - t, 3);

  // ---------- Click Spark: іскри при натисканні — тільки на вибраних кнопках ----------
  function clickSpark(selector, { color = 'rgb(141,211,203)', count = 7, radius = 22, size = 9, duration = 420 } = {}) {
    if (reduced || !selector) return;
    const canvas = document.createElement('canvas');
    canvas.className = 'spark-layer';
    document.body.appendChild(canvas);
    const ctx = canvas.getContext('2d');
    let sparks = [];
    let raf = 0;
    let dpr = 1;

    function fit() {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(window.innerWidth * dpr);
      canvas.height = Math.round(window.innerHeight * dpr);
    }
    fit();
    window.addEventListener('resize', fit);

    function frame(now) {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);
      sparks = sparks.filter((s) => now - s.t0 < duration);
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.lineCap = 'round';
      for (const s of sparks) {
        const p = easeOut((now - s.t0) / duration);
        const dist = p * radius;
        const len = size * (1 - p);
        const cx = Math.cos(s.a);
        const cy = Math.sin(s.a);
        ctx.beginPath();
        ctx.moveTo(s.x + cx * dist, s.y + cy * dist);
        ctx.lineTo(s.x + cx * (dist + len), s.y + cy * (dist + len));
        ctx.stroke();
      }
      raf = sparks.length ? requestAnimationFrame(frame) : 0;
    }

    document.addEventListener('click', (e) => {
      const target = e.target.closest && e.target.closest(selector);
      if (!target || target.disabled) return;
      const t0 = performance.now();
      for (let i = 0; i < count; i++) {
        sparks.push({ x: e.clientX, y: e.clientY, a: (Math.PI * 2 * i) / count, t0 });
      }
      if (!raf) raf = requestAnimationFrame(frame);
    });
  }

  // ---------- Spotlight Card: ледь помітне світло, що йде за курсором ----------
  function spotlight(selector) {
    if (reduced) return;
    let current = null;
    const off = () => { if (current) current.classList.remove('spot-on'); current = null; };
    document.addEventListener('pointermove', (e) => {
      if (e.pointerType !== 'mouse') return; // на тачскріні — без плями, вона лише заважає
      const card = e.target.closest && e.target.closest(selector);
      if (current !== card) off();
      if (!card) return;
      current = card;
      const r = card.getBoundingClientRect();
      card.classList.add('spotlight', 'spot-on');
      card.style.setProperty('--spot-x', `${e.clientX - r.left}px`);
      card.style.setProperty('--spot-y', `${e.clientY - r.top}px`);
    }, { passive: true });
    document.documentElement.addEventListener('mouseleave', off);
    window.addEventListener('blur', off);
  }

  // ---------- Count Up: число в тексті коротко «докручується» до нового значення ----------
  const NUM = /-?\d+(?:[.,]\d+)?/;
  function countText(el, text) {
    if (!el) return;
    text = String(text ?? '');
    const m = text.match(NUM);
    const tpl = m ? text.replace(NUM, '#') : null;
    const prev = el._count;
    if (el._countRaf) cancelAnimationFrame(el._countRaf);
    if (reduced || !m || !prev || prev.tpl !== tpl) {
      el.textContent = text;
      el._count = m ? { tpl, val: parseFloat(m[0].replace(',', '.')) } : null;
      return;
    }
    const to = parseFloat(m[0].replace(',', '.'));
    const decimals = (m[0].split(/[.,]/)[1] || '').length;
    const sep = m[0].includes(',') ? ',' : '.';
    const from = prev.val;
    el._count = { tpl, val: to };
    if (from === to) { el.textContent = text; return; }
    const t0 = performance.now();
    const dur = 450;
    const step = (now) => {
      const p = Math.min(1, (now - t0) / dur);
      const v = (from + (to - from) * easeOut(p)).toFixed(decimals).replace('.', sep);
      el.textContent = tpl.replace('#', v);
      el._countRaf = p < 1 ? requestAnimationFrame(step) : 0;
    };
    el._countRaf = requestAnimationFrame(step);
  }

  // ---------- Blur Text: слова заголовка один раз проявляються з легкого розмиття ----------
  function blurText(el, { delay = 60 } = {}) {
    if (!el || reduced) return;
    const words = el.textContent.trim().split(/\s+/);
    el.setAttribute('aria-label', el.textContent.trim());
    el.textContent = '';
    words.forEach((word, i) => {
      const span = document.createElement('span');
      span.className = 'blur-word';
      span.setAttribute('aria-hidden', 'true');
      span.style.animationDelay = `${i * delay}ms`;
      span.textContent = word;
      el.appendChild(span);
      if (i < words.length - 1) el.appendChild(document.createTextNode(' '));
    });
  }

  // ---------- Appear: картки .card-in з'являються по черзі (зсув 10px + прозорість) ----------
  function staggerCards(root = document.body) {
    if (reduced) return;
    let batch = 0;
    let scheduled = false;
    const mark = (el) => {
      el.style.setProperty('--i', String(batch++));
      el.addEventListener('animationend', () => el.style.removeProperty('--i'), { once: true });
    };
    root.querySelectorAll('.card-in').forEach(mark);
    batch = 0;
    new MutationObserver((records) => {
      for (const r of records) {
        r.addedNodes.forEach((n) => {
          if (n.nodeType !== 1) return;
          if (n.classList.contains('card-in')) mark(n);
          n.querySelectorAll?.('.card-in').forEach(mark);
        });
      }
      if (!scheduled) {
        scheduled = true;
        requestAnimationFrame(() => { batch = 0; scheduled = false; });
      }
    }).observe(root, { childList: true, subtree: true });
  }

  // ---------- Висота блоку: плавно розкрити / змінити / згорнути ----------
  // gapOf: відступ батьківського flex-gap, щоб і він не з'являвся стрибком.
  const gapOf = (el) => parseFloat(getComputedStyle(el.parentElement || el).rowGap) || 0;
  // З якого боку в блока flex-gap: зверху, якщо над ним є видимий сусід, інакше знизу
  // (перша картка списку), або ніде, якщо він у батька один.
  const visible = (n) => n && getComputedStyle(n).display !== 'none';
  function gapEdge(el) {
    for (let n = el.previousElementSibling; n; n = n.previousElementSibling) if (visible(n)) return 'marginTop';
    for (let n = el.nextElementSibling; n; n = n.nextElementSibling) if (visible(n)) return 'marginBottom';
    return null;
  }

  // Плавно перейти від висоти fromH (0 = блок щойно з'явився) до поточної.
  function growFrom(el, fromH) {
    if (!el || reduced || !el.animate) return;
    const toH = el.getBoundingClientRect().height;
    if (Math.abs(toH - fromH) < 1) return;
    const opening = fromH === 0;
    const edge = opening ? gapEdge(el) : null;
    const from = { height: `${fromH}px`, opacity: opening ? 0 : 1 };
    const to = { height: `${toH}px`, opacity: 1 };
    if (edge) { from[edge] = `${-gapOf(el)}px`; to[edge] = '0px'; }
    if (opening) Object.assign(from, { paddingTop: '0px', paddingBottom: '0px' }); // інакше відступи вискакують одразу
    el.style.overflow = 'hidden';
    const a = el.animate([from, to], { duration: opening ? 260 : 220, easing: EASE });
    a.onfinish = a.oncancel = () => { el.style.overflow = ''; };
  }

  // Плавно згорнути блок, потім викликати done() (зазвичай — перемалювати без нього).
  function collapse(el, done) {
    if (!el || reduced || !el.animate) { done(); return; }
    const h = el.getBoundingClientRect().height;
    el.style.overflow = 'hidden';
    const edge = gapEdge(el);
    const from = { height: `${h}px`, opacity: 1 };
    const to = { height: '0px', opacity: 0 };
    if (edge) { from[edge] = '0px'; to[edge] = `${-gapOf(el)}px`; }
    Object.assign(to, { paddingTop: '0px', paddingBottom: '0px' });
    const a = el.animate([from, to], { duration: 200, easing: EASE, fill: 'forwards' });
    // Спершу done() ховає/прибирає блок, потім знімаємо fill — інакше блок, показаний
    // знову (банер), лишився б з висотою 0
    a.onfinish = () => { done(); a.cancel(); el.style.overflow = ''; };
    return a;
  }

  // Показати / сховати блок, що перемикається класами hidden + display (flex):
  // плавно розкриває висоту замість стрибка розмітки під ним.
  function reveal(el, show, display = 'flex') {
    if (!el) return;
    const shown = !el.classList.contains('hidden');
    // Ще згортається, а його вже показують знову — зупиняємо згортання, блок лишається
    if (el._hiding) { el._hiding.cancel(); el._hiding = null; el.style.overflow = ''; }
    if (show) {
      el.classList.remove('hidden');
      el.classList.add(display);
      if (!shown) growFrom(el, 0);
    } else if (shown) {
      if (reduced || !el.animate) { el.classList.add('hidden'); el.classList.remove(display); return; }
      el._hiding = collapse(el, () => { el._hiding = null; el.classList.add('hidden'); el.classList.remove(display); });
    }
  }

  // Плавно прибрати елементи (зникнення + зсув), потім done().
  function fadeOut(els, done) {
    els = Array.from(els || []);
    if (!els.length || reduced) { done(); return; }
    let left = els.length;
    els.forEach((el) => {
      const a = el.animate([{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translateY(6px)' }],
        { duration: 160, easing: EASE, fill: 'forwards' });
      a.onfinish = () => { if (--left === 0) done(); };
    });
  }

  window.Motion = { reduced, clickSpark, spotlight, countText, blurText, staggerCards, growFrom, collapse, fadeOut, reveal };
})();
