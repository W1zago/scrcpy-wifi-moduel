(() => {
  const api = window.electronAPI;

  if (!api) {
    console.error('Electron API is not available.');
  }

  // Анімації (motion.js, порти з reactbits.dev); без motion.js усе працює як раніше
  const M = window.Motion || null;
  // Тексти бекенда англійські (вони ж у лозі) — для вікна перекладаємо (messages.js)
  const tr = window.translateMessage || ((text) => String(text ?? ''));
  if (M) {
    M.clickPulse('.connect-btn, .recent-connect-btn, #manual-connect-btn');
    M.spotlight('#device-list > div, #recent-list > div, #phone-app-section > div, #manual-section');
    M.blurText(document.getElementById('app-title'));
    M.staggerCards();
  }
  // Картки недавніх, що вже з'являлись: при перемальовуванні не анімуємо їх знову
  const seenRecent = new Set();

  // Показати / сховати блок (hidden <-> flex) плавно, щоб розмітка під ним не стрибала
  function toggleBlock(el, show) {
    if (!el) return;
    if (M) { M.reveal(el, show); return; }
    el.classList.toggle('hidden', !show);
    el.classList.toggle('flex', show);
  }

  // Плавно згорнути панель розблокування, потім закрити її і перемалювати список
  function closePin(ip, after) {
    const panel = document.querySelector(`#recent-list .pin-panel[data-ip="${CSS.escape(ip)}"]`);
    const finish = () => { pinOpen.delete(ip); if (after) after(); renderRecent(); };
    if (M && panel) M.collapse(panel, finish); else finish();
  }

  // Стан застосунку
  let devices = [];
  let scanning = true; // бекенд починає скан сам при старті
  let toastTimeout = null;
  // Непідписані (живі IP без даних ADB) сховані, поки юзер не попросить
  let showUnsigned = false;
  let recent = [];
  // IP телефонів, у яких відкрите поле PIN для розблокування
  const pinOpen = new Set();
  const pinNote = {};
  const pinMode = {};     // ip -> 'pin' | 'password' | 'pattern' | 'swipe'
  const patternSeq = {};  // ip -> намальовані точки, напр. '14789'

  // Сітка графічного ключа 3x3: точки як на клавіатурі телефону (1 2 3 / 4 5 6 / 7 8 9)
  const PAT_SIZE = 126;
  const PAT_STEP = PAT_SIZE / 3;
  const patXY = (n) => {
    const i = n - 1;
    return [PAT_STEP / 2 + (i % 3) * PAT_STEP, PAT_STEP / 2 + Math.floor(i / 3) * PAT_STEP];
  };
  function patternSvg(ip, seq) {
    const pts = seq.split('').map(Number).map(patXY);
    const line = pts.length > 1
      ? `<polyline points="${pts.map(p => p.join(',')).join(' ')}" class="fill-none stroke-primary" stroke-width="4" stroke-linecap="round" stroke-linejoin="round" opacity="0.8"/>`
      : '';
    const dots = [1, 2, 3, 4, 5, 6, 7, 8, 9].map(n => {
      const [x, y] = patXY(n);
      const on = seq.includes(String(n));
      return `<circle cx="${x}" cy="${y}" r="${on ? 8 : 5}" class="${on ? 'fill-primary' : 'fill-outline-variant'}"/>`;
    }).join('');
    return `<svg class="pattern-pad cursor-pointer touch-none shrink-0 rounded-lg bg-surface-container-high border border-outline-variant" data-ip="${ip}"
                 width="${PAT_SIZE}" height="${PAT_SIZE}" viewBox="0 0 ${PAT_SIZE} ${PAT_SIZE}">${line}${dots}</svg>`;
  }

  // Малювання мишкою: натиснути на точку і вести; пропущену середню точку
  // додаємо самі, як це робить Android (1->3 = 1,2,3, якщо 2 ще не було).
  function attachPatternPad(svg, ip, onChange) {
    let drawing = false;
    const hit = (ev) => {
      const r = svg.getBoundingClientRect();
      const x = (ev.clientX - r.left) * PAT_SIZE / r.width;
      const y = (ev.clientY - r.top) * PAT_SIZE / r.height;
      for (let n = 1; n <= 9; n++) {
        const [px, py] = patXY(n);
        if ((x - px) ** 2 + (y - py) ** 2 <= 17 * 17) return n;
      }
      return 0;
    };
    const add = (n) => {
      let seq = patternSeq[ip] || '';
      if (!n || seq.includes(String(n))) return;
      const last = Number(seq.slice(-1));
      if (last) {
        const [ar, ac] = [Math.floor((last - 1) / 3), (last - 1) % 3];
        const [br, bc] = [Math.floor((n - 1) / 3), (n - 1) % 3];
        if ((ar + br) % 2 === 0 && (ac + bc) % 2 === 0) {
          const mid = ((ar + br) / 2) * 3 + (ac + bc) / 2 + 1;
          if (!seq.includes(String(mid))) seq += mid;
        }
      }
      patternSeq[ip] = seq + n;
      onChange();
    };
    svg.addEventListener('pointerdown', (ev) => {
      ev.preventDefault();
      svg.setPointerCapture(ev.pointerId);
      drawing = true;
      patternSeq[ip] = '';
      add(hit(ev));
      onChange();
    });
    svg.addEventListener('pointermove', (ev) => { if (drawing) add(hit(ev)); });
    const stop = () => { drawing = false; };
    svg.addEventListener('pointerup', stop);
    svg.addEventListener('pointercancel', stop);
  }

  // Вибір якості пам'ятаємо між запусками
  const qualitySelect = document.getElementById('quality-select');
  try {
    const saved = localStorage.getItem('quality');
    if (qualitySelect && saved) qualitySelect.value = saved;
  } catch (e) { /* localStorage недоступний — не страшно */ }
  // Випадний список якості: кнопка + меню замість системного вікна <select>
  (function qualityDropdown() {
    const dd = document.getElementById('quality-dd');
    const btn = document.getElementById('quality-btn');
    const menu = document.getElementById('quality-menu');
    const label = document.getElementById('quality-label');
    if (!dd || !btn || !menu || !qualitySelect) return;
    const opts = Array.from(qualitySelect.options);
    const labelOf = (o) => `Якість: ${o.text.toLowerCase()}`;
    menu.innerHTML = opts.map((o) => `
      <button type="button" role="option" class="dd-item text-label-md" data-value="${o.value}">
        <span>${escapeHtml(o.text)}</span><span class="dd-check material-symbols-outlined">check</span>
      </button>`).join('');
    const items = Array.from(menu.querySelectorAll('.dd-item'));
    const sync = () => {
      const cur = qualitySelect.selectedOptions[0] || opts[0];
      label.textContent = labelOf(cur);
      items.forEach((it) => it.setAttribute('aria-selected', String(it.dataset.value === cur.value)));
    };
    const setOpen = (open) => {
      dd.classList.toggle('open', open);
      menu.inert = !open; // закрите меню невидиме — Tab не повинен заходити в його пункти
      btn.setAttribute('aria-expanded', String(open));
      if (open) (items.find((it) => it.getAttribute('aria-selected') === 'true') || items[0]).focus();
    };
    btn.addEventListener('click', () => setOpen(!dd.classList.contains('open')));
    items.forEach((it) => it.addEventListener('click', () => {
      if (qualitySelect.value !== it.dataset.value) {
        qualitySelect.value = it.dataset.value;
        qualitySelect.dispatchEvent(new Event('change'));
      }
      sync();
      setOpen(false);
      btn.focus();
    }));
    menu.addEventListener('keydown', (e) => {
      const i = items.indexOf(document.activeElement);
      if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length].focus(); }
      if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
      if (e.key === 'Escape') { setOpen(false); btn.focus(); }
      if (e.key === 'Tab') setOpen(false); // фокус іде далі сам
    });
    document.addEventListener('pointerdown', (e) => { if (!dd.contains(e.target)) setOpen(false); });
    window.addEventListener('blur', () => setOpen(false));
    menu.inert = true;
    sync();
  })();
  qualitySelect?.addEventListener('change', () => {
    try { localStorage.setItem('quality', qualitySelect.value); } catch (e) { /* ignore */ }
  });
  const quality = () => (qualitySelect ? qualitySelect.value : 'auto');

  // IP, до яких зараз іде підключення: їхні кнопки неактивні, поки не прийде результат
  const connecting = new Map(); // ip -> запасний таймер
  const CONNECT_MAX_MS = 180000; // бекенд не відповів зовсім — не лишаємо кнопку мертвою
  const CONNECT_BTNS = '.connect-btn, .recent-connect-btn, .probe-btn';

  function applyConnecting() {
    const paint = (btn, on, busyText) => {
      if (btn.disabled === on) return;
      if (on) btn.dataset.label = btn.textContent;
      btn.textContent = on ? busyText : btn.dataset.label;
      btn.disabled = on;
      btn.setAttribute('aria-busy', String(on));
    };
    document.querySelectorAll(CONNECT_BTNS).forEach((btn) =>
      paint(btn, connecting.has(btn.dataset.ip), btn.classList.contains('probe-btn') ? 'Шукаю…' : 'Підключаю…'));
    const manual = document.getElementById('manual-connect-btn');
    if (manual) paint(manual, connecting.has(document.getElementById('manual-ip')?.value.trim()), '…');
    updateSpinner();
  }

  function startConnecting(ip) {
    clearTimeout(connecting.get(ip));
    connecting.set(ip, setTimeout(() => stopConnecting(ip), CONNECT_MAX_MS));
    applyConnecting();
  }

  // Без ip — для загальної помилки бекенда: невідомо, чия вона, тож звільняємо всі кнопки
  function stopConnecting(ip) {
    for (const key of ip ? [ip] : [...connecting.keys()]) {
      clearTimeout(connecting.get(key));
      connecting.delete(key);
    }
    applyConnecting();
  }

  function connectTo(ip, port, label) {
    if (connecting.has(ip)) return;
    hideError();
    startConnecting(ip);
    showToast(label || `Підключення до ${ip}:${port}...`);
    if (api) api.connectDevice(ip, port, quality());
  }

  function pairWith(ip, port, code) {
    if (connecting.has(ip)) return;
    hideError();
    startConnecting(ip);
    showToast(`Парування з ${ip}:${port}...`);
    if (api) api.pairDevice(ip, port, code, quality());
  }

  function unlockPhone(ip, pin, kind = '') {
    hideError();
    showToast(`Розблокування ${ip}...`);
    if (api && api.unlockDevice) api.unlockDevice(ip, pin, kind);
  }

  // Помилка лишається на екрані, поки її не закрили або не почали нову спробу
  function showError(title, text) {
    const banner = document.getElementById('error-banner');
    if (!banner) return;
    document.getElementById('error-title').textContent = title;
    document.getElementById('error-text').textContent = text || '';
    toggleBlock(banner, true);
  }

  function hideError() {
    const banner = document.getElementById('error-banner');
    if (!banner) return;
    toggleBlock(banner, false);
  }
  document.getElementById('error-close')?.addEventListener('click', hideError);

  function timeAgo(ts) {
    if (!ts) return '';
    const sec = Math.max(0, Math.floor(Date.now() / 1000 - ts));
    if (sec < 60) return 'щойно';
    if (sec < 3600) return `${Math.floor(sec / 60)} хв тому`;
    if (sec < 86400) return `${Math.floor(sec / 3600)} год тому`;
    return `${Math.floor(sec / 86400)} дн тому`;
  }

  function renderRecent() {
    const section = document.getElementById('recent-section');
    const list = document.getElementById('recent-list');
    if (!section || !list) return;
    if (!recent.length) {
      // Список не чистимо: секція згортається разом зі старим вмістом, а не стрибком
      toggleBlock(section, false);
      return;
    }
    // Висоти відкритих панелей до перемальовування — щоб зміна була плавною, а не стрибком
    const panelH = {};
    list.querySelectorAll('.pin-panel').forEach((el) => { panelH[el.dataset.ip] = el.getBoundingClientRect().height; });
    list.innerHTML = recent.map((raw) => {
      const d = escapeDevice(raw);
      const open = pinOpen.has(raw.ip);
      const KIND_LABEL = { pin: 'PIN', password: 'пароль', pattern: 'графічний ключ', swipe: 'свайп' };
      const settingsBtn = `<button class="unlock-settings-btn w-7 h-7 rounded-lg flex items-center justify-center text-on-surface-variant hover:bg-surface-container-high transition-colors duration-150" title="Налаштувати розблокування (спосіб, калібрування сітки)" data-ip="${d.ip}"><span class="material-symbols-outlined text-[16px]">tune</span></button>`;
      const mode = pinMode[raw.ip] || (raw.lock_kind || 'pin');
      const tab = (m, label) => `<button class="pin-mode-btn px-space-sm py-0.5 rounded-md text-label-sm ${mode === m ? 'bg-primary-container text-on-primary-container' : 'text-on-surface-variant hover:bg-surface-container-high'}" data-ip="${d.ip}" data-mode="${m}">${label}</button>`;
      const seq = patternSeq[raw.ip] || '';
      const btnGhost = 'px-space-sm py-1 rounded-lg text-label-md text-on-surface-variant hover:bg-surface-container-high transition-colors duration-150';
      const okBtn = `<button class="pin-ok-btn px-space-md py-1.5 rounded-lg bg-primary-container text-on-primary-container text-label-md font-medium hover:bg-primary transition-colors duration-150" data-ip="${d.ip}">Розблокувати</button>`;
      const cancelBtn = `<button class="pin-cancel-btn ${btnGhost}" data-ip="${d.ip}">Закрити</button>`;
      const textInput = (type, placeholder, numeric) => `
            <div class="flex items-center gap-space-xs">
              <div class="relative flex-1 min-w-0">
                <input type="password" ${numeric ? 'inputmode="numeric" pattern="[0-9]*"' : ''} autocomplete="off" maxlength="${numeric ? 16 : 64}" placeholder="${placeholder}" data-ip="${d.ip}" data-kind="${type}"
                       class="pin-input w-full rounded-lg bg-surface-container-high border border-outline-variant pl-space-sm pr-8 py-1.5 font-mono text-mono-sm text-on-surface placeholder:text-outline focus:border-primary focus:ring-0">
                <button class="pin-eye-btn absolute right-1 top-1/2 -translate-y-1/2 w-6 h-6 flex items-center justify-center text-on-surface-variant hover:text-on-surface" title="Показати / сховати" data-ip="${d.ip}" tabindex="-1"><span class="material-symbols-outlined text-[16px]">visibility</span></button>
              </div>
              ${cancelBtn}${okBtn}
            </div>`;
      const gridState = raw.has_grid
        ? '<span class="text-primary">Сітку відкалібровано для цього телефону.</span>'
        : 'Сітка: типове розташування. Якщо ключ іде мимо точок — відкалібруйте.';
      let body;
      if (mode === 'pattern') {
        body = `
            <div class="flex items-start gap-space-md">
              ${patternSvg(d.ip, seq)}
              <div class="flex flex-col gap-space-xs flex-1 min-w-0">
                <span class="pattern-hint text-label-sm text-on-surface-variant">${seq.length >= 4 ? `Точок: ${seq.length}` : 'Натисніть на точку й ведіть мишкою, мінімум 4 точки.'}</span>
                <div class="flex items-center gap-space-xs flex-wrap">
                  <button class="pattern-clear-btn ${btnGhost}" data-ip="${d.ip}">Очистити</button>${cancelBtn}${okBtn}
                </div>
                <div class="flex flex-col gap-1 pt-space-xs border-t border-outline-variant">
                  <span class="text-label-sm text-on-surface-variant">${gridState}</span>
                  <div class="flex items-center gap-space-xs flex-wrap">
                    <button class="pattern-calibrate-btn ${btnGhost} flex items-center gap-1" data-ip="${d.ip}" title="На телефоні торкнетесь лівої верхньої і правої нижньої точки"><span class="material-symbols-outlined text-[16px]">crop_free</span>Калібрувати</button>
                    <button class="pattern-test-btn ${btnGhost} flex items-center gap-1" data-ip="${d.ip}" title="ПК торкнеться центральної точки на телефоні — видно, чи влучає. Спробою не рахується"><span class="material-symbols-outlined text-[16px]">my_location</span>Перевірити</button>
                    ${raw.has_grid ? `<button class="pattern-reset-btn ${btnGhost}" data-ip="${d.ip}">Скинути</button>` : ''}
                  </div>
                </div>
              </div>
            </div>`;
      } else if (mode === 'swipe') {
        body = `
            <div class="flex items-center gap-space-xs">
              <span class="flex-1 min-w-0 text-label-sm text-on-surface-variant">Телефон без PIN, пароля і ключа: ПК просто розбудить екран і проведе вгору.</span>
              ${cancelBtn}${okBtn}
            </div>`;
      } else if (mode === 'password') {
        body = textInput('password', 'Пароль (літери, цифри, символи)', false);
      } else {
        body = textInput('pin', 'PIN (лише цифри)', true);
      }
      const savedLine = raw.has_pin
        ? `<div class="flex items-center justify-between gap-space-sm text-label-sm text-on-surface-variant">
              <span>Збережено: ${KIND_LABEL[raw.lock_kind] || 'PIN'}. Кнопка «Розблокувати» в рядку використовує його одразу.</span>
              <button class="forget-pin-btn shrink-0 px-space-sm py-0.5 rounded-md text-label-sm text-error hover:bg-error-container/20" data-ip="${d.ip}">Видалити збережене</button>
            </div>` : '';
      const pinRow = open ? `
          <div class="pin-panel flex flex-col gap-space-xs pt-space-sm border-t border-outline-variant" data-ip="${d.ip}">
            <div class="flex items-center gap-1 flex-wrap">
              <span class="text-label-sm text-on-surface-variant mr-1">Спосіб:</span>
              ${tab('pin', 'PIN')}${tab('password', 'Пароль')}${tab('pattern', 'Графічний ключ')}${tab('swipe', 'Без пароля')}
            </div>
            <span class="text-label-sm text-on-surface-variant">${escapeHtml(pinNote[raw.ip] || 'Як розблоковується телефон? Збережеться зашифрованим на цьому ПК.')}</span>
            ${savedLine}${body}
          </div>` : '';
      const fresh = !seenRecent.has(raw.ip);
      seenRecent.add(raw.ip);
      return `
        <div data-card-ip="${d.ip}" class="${fresh ? 'card-in ' : ''}bg-surface-container border border-outline-variant rounded-xl px-space-md py-space-sm flex flex-col gap-space-sm">
        <div class="flex items-center justify-between gap-space-sm">
          <div class="flex items-center gap-space-sm min-w-0">
            <div class="w-8 h-8 rounded-lg bg-surface-container-high border border-outline-variant flex items-center justify-center text-on-surface-variant shrink-0">
              <span class="material-symbols-outlined text-[18px]">smartphone</span>
            </div>
            <div class="flex flex-col min-w-0">
              <span class="flex items-center gap-space-sm min-w-0">
                <span class="text-body-md font-medium text-on-surface truncate">${d.name || 'Android Device'}</span>
                <span class="recent-online hidden shrink-0 text-label-sm text-primary" title="Телефон знайдено в мережі зараз">● в мережі</span>
              </span>
              <span class="font-mono text-mono-sm text-on-surface-variant truncate">${d.ip}:${d.port} <span class="font-sans text-label-sm">• ${escapeHtml(timeAgo(raw.last_connected))}</span></span>
            </div>
          </div>
          <div class="flex items-center gap-space-xs shrink-0">
            <button class="forget-btn px-space-sm py-1 rounded-lg text-label-md text-error hover:bg-error-container/20 transition-colors duration-150" title="Забути пристрій" data-ip="${d.ip}">Забути</button>
            ${settingsBtn}
            ${open ? '' : `<button class="unlock-btn px-space-sm py-1.5 rounded-lg border border-outline-variant text-on-surface text-label-md flex items-center gap-1 hover:bg-surface-container-high transition-colors duration-150"
                    title="${raw.has_pin ? 'Розбудити й розблокувати збереженим способом' : 'Розблокувати телефон через ADB'}" data-ip="${d.ip}">
              <span class="material-symbols-outlined text-[16px]">lock_open</span>Розблокувати</button>`}
            <button class="recent-connect-btn px-space-md py-1.5 rounded-lg bg-primary-container text-on-primary-container text-label-md font-medium hover:bg-primary transition-colors duration-150"
                    data-ip="${d.ip}" data-port="${d.port}">Підключити</button>
          </div>
        </div>${pinRow}
        </div>`;
    }).join('');
    // Висоту секції міряємо вже з новим вмістом
    toggleBlock(section, true);
    updateRecentOnline();
    applyConnecting();
    list.querySelectorAll('.pin-panel').forEach((el) => {
      const fromH = panelH[el.dataset.ip] || 0;
      if (M) M.growFrom(el, fromH);
      // Щойно відкрита панель могла опинитись нижче краю вікна — докрутити до неї
      if (!fromH) {
        const card = el.parentElement;
        setTimeout(() => card.scrollIntoView({ block: 'nearest', behavior: M && M.reduced ? 'auto' : 'smooth' }), M ? 270 : 0);
      }
    });

    list.querySelectorAll('.unlock-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const ip = e.currentTarget.dataset.ip;
        const dev = recent.find(d => d.ip === ip);
        if (dev && dev.has_pin) {
          unlockPhone(ip, '');
        } else {
          pinOpen.add(ip);
          renderRecent();
        }
      });
    });
    const submitPin = (ip) => {
      const dev = recent.find(d => d.ip === ip) || {};
      const kind = pinMode[ip] || dev.lock_kind || 'pin';
      let pin = '';
      if (kind === 'swipe') {
        pin = '';
      } else if (kind === 'pattern') {
        pin = patternSeq[ip] || '';
        if (pin.length < 4) { showToast('Ключ: з\'єднайте мінімум 4 точки', true); return; }
      } else {
        const input = list.querySelector(`.pin-input[data-ip="${CSS.escape(ip)}"]`);
        pin = input ? input.value : '';
        if (!pin) { input?.focus(); return; }
        if (kind === 'pin' && !/^[0-9]{4,16}$/.test(pin)) {
          showToast('PIN — від 4 до 16 цифр. Для літер оберіть «Пароль»', true);
          input?.focus();
          return;
        }
      }
      pinOpen.delete(ip);
      delete pinNote[ip];
      delete patternSeq[ip];
      renderRecent();
      unlockPhone(ip, pin, kind);
    };
    list.querySelectorAll('.pin-mode-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const { ip, mode } = e.currentTarget.dataset;
        pinMode[ip] = mode;
        renderRecent();
      });
    });
    list.querySelectorAll('.unlock-settings-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const ip = e.currentTarget.dataset.ip;
        if (pinOpen.has(ip)) { closePin(ip); return; }
        pinOpen.add(ip);
        renderRecent();
      });
    });
    list.querySelectorAll('.pin-eye-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const input = e.currentTarget.parentElement.querySelector('.pin-input');
        if (!input) return;
        input.type = input.type === 'password' ? 'text' : 'password';
        e.currentTarget.querySelector('span').textContent = input.type === 'password' ? 'visibility' : 'visibility_off';
        input.focus();
      });
    });
    list.querySelectorAll('.pattern-test-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        hideError();
        showToast('Торкаюсь центральної точки на телефоні...');
        if (api && api.testGrid) api.testGrid(e.currentTarget.dataset.ip);
      });
    });
    list.querySelectorAll('.pattern-reset-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const ip = e.currentTarget.dataset.ip;
        recent = recent.map(d => (d.ip === ip ? { ...d, has_grid: false } : d));
        renderRecent();
        if (api && api.forgetGrid) api.forgetGrid(ip);
        showToast('Калібрування скинуто');
      });
    });
    list.querySelectorAll('.pattern-calibrate-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        hideError();
        if (api && api.calibrateGrid) api.calibrateGrid(e.currentTarget.dataset.ip);
      });
    });
    list.querySelectorAll('.pattern-clear-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        patternSeq[e.currentTarget.dataset.ip] = '';
        renderRecent();
      });
    });
    list.querySelectorAll('.pattern-pad').forEach(svg => {
      const ip = svg.dataset.ip;
      // Перемальовуємо лише саму сітку, щоб не губити захоплення миші
      attachPatternPad(svg, ip, () => {
        const seq = patternSeq[ip] || '';
        const tmp = document.createElement('div');
        tmp.innerHTML = patternSvg(ip, seq);
        svg.innerHTML = tmp.firstElementChild.innerHTML;
        const hint = svg.parentElement.querySelector('.pattern-hint');
        if (hint) hint.textContent = seq.length >= 4 ? `Точок: ${seq.length}` : 'Натисніть на точку й ведіть мишкою, мінімум 4 точки.';
      });
    });
    list.querySelectorAll('.pin-ok-btn').forEach(btn => {
      btn.addEventListener('click', (e) => submitPin(e.currentTarget.dataset.ip));
    });
    list.querySelectorAll('.pin-input').forEach(input => {
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') submitPin(e.currentTarget.dataset.ip);
        if (e.key === 'Escape') closePin(e.currentTarget.dataset.ip);
      });
    });
    list.querySelector('.pin-input')?.focus();
    list.querySelectorAll('.pin-cancel-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const ip = e.currentTarget.dataset.ip;
        closePin(ip, () => { delete pinNote[ip]; });
      });
    });
    list.querySelectorAll('.forget-pin-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const ip = e.currentTarget.dataset.ip;
        recent = recent.map(d => (d.ip === ip ? { ...d, has_pin: false, lock_kind: '' } : d));
        renderRecent();
        if (api && api.forgetPin) api.forgetPin(ip);
        showToast(`Збережене розблокування для ${ip} видалено`);
      });
    });

    list.querySelectorAll('.recent-connect-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const { ip, port } = e.currentTarget.dataset;
        // Якщо порт змінився (перезавантаження телефону) — бекенд підбере новий сам
        connectTo(ip, parseInt(port, 10), `Підключення до ${ip}... (порт підберу, якщо змінився)`);
      });
    });
    list.querySelectorAll('.forget-btn').forEach(btn => {
      btn.addEventListener('click', (e) => forgetWithUndo(e.currentTarget.dataset.ip));
    });
  }

  // «Забути» стирає пристрій разом зі збереженим розблокуванням і калібруванням,
  // тому спершу лише ховаємо картку, а бекенду кажемо через UNDO_MS — якщо не скасували.
  const UNDO_MS = 5000;
  const pendingForget = new Map(); // ip -> { timer, dev, index }

  function commitForget(ip) {
    const p = pendingForget.get(ip);
    if (!p) return;
    clearTimeout(p.timer);
    pendingForget.delete(ip);
    if (api && api.forgetDevice) api.forgetDevice(ip);
  }

  function forgetWithUndo(ip) {
    const index = recent.findIndex(d => d.ip === ip);
    if (index < 0) return;
    const dev = recent[index];
    const timer = setTimeout(() => commitForget(ip), UNDO_MS);
    pendingForget.set(ip, { timer, dev, index });
    pinOpen.delete(ip);
    const finish = () => { recent = recent.filter(d => d.ip !== ip); renderRecent(); renderDeviceList(); };
    // Остання картка — згортаємо одразу всю секцію, а не картку, а потім заголовок
    const card = document.querySelector(`#recent-list > [data-card-ip="${CSS.escape(ip)}"]`);
    if (M && card && recent.length > 1) M.collapse(card, finish); else finish();
    showUndo(`${dev.name || ip} забуто`, () => {
      const p = pendingForget.get(ip);
      if (!p) return;
      clearTimeout(p.timer);
      pendingForget.delete(ip);
      if (!recent.some(d => d.ip === ip)) {
        recent.splice(Math.min(p.index, recent.length), 0, p.dev);
        seenRecent.delete(ip); // повернута картка з'являється знову
      }
      renderRecent();
      renderDeviceList();
    });
  }

  // Helper: Toast повідомлення
  function showToast(text, isError = false) {
    const toast = document.getElementById('toast');
    const toastText = document.getElementById('toast-text');
    if (!toast || !toastText) return;

    toastText.textContent = text;
    toast.firstElementChild.className = isError
      ? 'soft-shadow px-space-md py-1.5 rounded-xl bg-surface-container-high border border-error/40 text-error text-label-md'
      : 'soft-shadow px-space-md py-1.5 rounded-xl bg-surface-container-high border border-outline-variant text-on-surface text-label-md';

    toast.classList.remove('opacity-0', 'translate-y-2');
    toast.classList.add('opacity-100', 'translate-y-0');

    clearTimeout(toastTimeout);
    toastTimeout = setTimeout(hideToast, 2800);
  }

  function hideToast() {
    const toast = document.getElementById('toast');
    if (!toast) return;
    clearTimeout(toastTimeout);
    toast.classList.remove('opacity-100', 'translate-y-0');
    toast.classList.add('opacity-0', 'translate-y-2');
  }

  // Тост зі «Скасувати» — окремий для кожної дії й живе весь UNDO_MS:
  // звичайні тости його не витісняють, бо дія все одно виконається.
  function showUndo(text, onUndo) {
    const box = document.getElementById('undo-stack');
    if (!box) return;
    const row = document.createElement('div');
    row.className = 'card-in soft-shadow px-space-md py-1.5 rounded-xl bg-surface-container-high border border-outline-variant text-on-surface text-label-md flex items-center gap-2';
    const label = document.createElement('span');
    label.className = 'min-w-0 break-words';
    label.textContent = text;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'toast-action shrink-0';
    btn.textContent = 'Скасувати';
    const timer = setTimeout(() => row.remove(), UNDO_MS);
    btn.addEventListener('click', () => { clearTimeout(timer); row.remove(); onUndo(); });
    row.append(label, btn);
    box.append(row);
  }

  // Helper: екранування HTML (дані з мережі не повинні ставати розміткою)
  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    })[ch]);
  }

  function escapeDevice(device) {
    const out = { ...device };
    for (const key of ['name', 'ip', 'port']) {
      if (out[key] != null) out[key] = escapeHtml(out[key]);
    }
    return out;
  }

  // Рендеринг списку пристроїв
  // Анімація появи — лише для нових карток, а не для всього списку при кожній події
  const seenCards = new Set();
  const CARD_BASE = 'bg-surface-container border border-outline-variant rounded-xl p-space-md flex flex-col justify-between gap-space-sm min-w-0';
  const BTN_PRIMARY = 'px-space-md py-1.5 rounded-lg bg-primary-container text-on-primary-container text-label-md font-medium hover:bg-primary transition-colors duration-150 shrink-0';
  const BTN_GHOST = 'px-space-md py-1.5 rounded-lg bg-surface-container-high border border-outline-variant text-on-surface text-label-md hover:bg-surface-variant transition-colors duration-150 shrink-0';

  function cardHead(iconClass, icon, title, subtitle, titleMono = false) {
    return `
      <div class="flex items-center gap-space-sm min-w-0">
        <div class="w-9 h-9 rounded-lg bg-surface-container-high border border-outline-variant flex items-center justify-center shrink-0 ${iconClass}">
          <span class="material-symbols-outlined text-[20px]">${icon}</span>
        </div>
        <div class="flex flex-col min-w-0">
          <span class="text-body-md font-medium text-on-surface truncate ${titleMono ? 'font-mono' : ''}">${title}</span>
          <span class="font-mono text-mono-sm text-on-surface-variant truncate">${subtitle}</span>
        </div>
      </div>`;
  }

  function pill(kind, text) {
    const styles = {
      primary: 'bg-primary-container/15 border-primary/30 text-primary',
      secondary: 'bg-secondary-container/30 border-secondary/30 text-secondary',
      neutral: 'bg-surface-container-high border-outline-variant text-on-surface-variant'
    };
    return `<span class="inline-flex items-center gap-1 px-space-sm py-[2px] rounded-full border text-label-sm truncate ${styles[kind]}">${text}</span>`;
  }

  // Позначка «в мережі» на картках недавніх — змінюється на місці, без перемальовування
  // (щоб не губити відкриту панель розблокування). Порт беремо свіжий, якщо змінився.
  function updateRecentOnline() {
    document.querySelectorAll('#recent-list > [data-card-ip]').forEach((card) => {
      const ip = card.dataset.cardIp;
      const live = devices.find(d => d.ip === ip && d.kind !== 'net' && d.kind !== 'pair' && d.state !== 'no_adb');
      card.querySelector('.recent-online')?.classList.toggle('hidden', !live);
      const btn = card.querySelector('.recent-connect-btn');
      if (btn && live && live.port) btn.dataset.port = String(live.port);
    });
  }

  function renderDeviceList() {
    const container = document.getElementById('device-list');
    const noDevicesMsg = document.getElementById('no-devices-msg');
    const countLabel = document.getElementById('device-count-label');
    const toggleLabel = document.getElementById('toggle-unsigned-label');
    const toggleBox = document.getElementById('toggle-unsigned');
    const toggleText = document.getElementById('toggle-unsigned-text');

    // Телефон, що вже є в «Недавніх», тут не дублюємо: там він позначається «в мережі».
    // Картку спарювання лишаємо — це інша дія.
    const recentIps = new Set(recent.map(d => d.ip));
    const shown = devices.filter(d => d.kind === 'pair' || !recentIps.has(d.ip));
    const signed = shown.filter(d => d.kind !== 'net');
    const unsigned = shown.filter(d => d.kind === 'net');
    const visible = showUnsigned ? shown : signed;
    updateRecentOnline();

    if (countLabel) {
      const label = signed.length ? `Знайдені пристрої (${signed.length})` : 'Знайдені пристрої';
      if (M) M.countText(countLabel, label); else countLabel.textContent = label;
    }

    // Перемикач "Показати непідписані" — тільки коли такі є
    if (toggleLabel) {
      if (unsigned.length > 0) {
        toggleLabel.classList.remove('hidden');
        toggleLabel.classList.add('flex');
        if (toggleText) toggleText.textContent = `Показати непідписані (${unsigned.length})`;
      } else {
        toggleLabel.classList.add('hidden');
        toggleLabel.classList.remove('flex');
        showUnsigned = false;
      }
      if (toggleBox) toggleBox.checked = showUnsigned;
    }

    if (visible.length === 0) {
      const noText = document.getElementById('no-devices-text');
      if (noText) {
        noText.textContent = scanning ? 'Шукаю доступні пристрої у Wi-Fi мережі…'
          : (devices.length ? 'Інших пристроїв не знайдено' : 'Пристроїв не знайдено. Натисніть «Пересканувати».');
      }
      if (noDevicesMsg) noDevicesMsg.classList.remove('hidden');
      if (container) {
        container.innerHTML = '';
        container.classList.add('hidden');
      }
      return;
    }

    if (noDevicesMsg) noDevicesMsg.classList.add('hidden');
    container.classList.remove('hidden');

    container.innerHTML = visible.map((rawDevice) => {
      // name/ip/port приходять з мережі (mDNS) — екрануємо перед вставкою в innerHTML
      const device = escapeDevice(rawDevice);
      const name = device.name || 'Android Device';
      const key = `${rawDevice.kind}|${rawDevice.ip}|${rawDevice.port}`;
      const CARD = `${seenCards.has(key) ? '' : 'card-in '}${CARD_BASE}`;
      seenCards.add(key);

      if (device.kind === 'net') {
        return `
          <div class="${CARD}" data-kind="net">
            ${cardHead('text-on-surface-variant', 'lan', device.ip, 'порт невідомий', true)}
            <div class="flex items-center justify-between gap-space-sm pt-1">
              ${pill('neutral', 'Знайдемо самі (~20 с)')}
              <button class="probe-btn ${BTN_GHOST}" data-ip="${device.ip}">Знайти порти</button>
            </div>
          </div>`;
      }

      if (device.kind === 'pair') {
        return `
          <div class="${CARD}">
            ${cardHead('text-secondary', 'smartphone', name, `${device.ip}:${device.port}`)}
            <div class="flex items-center justify-between gap-space-sm pt-1">
              ${pill('secondary', 'Спарювання')}
              <button class="code-btn ${BTN_GHOST}" title="Ввести 6-значний код із «Бездротового налагодження»"
                      data-ip="${device.ip}" data-port="${device.port}">Код</button>
            </div>
          </div>`;
      }

      // Телефон у Tailscale, але adb на ньому не слухає 5555 (зазвичай після перезавантаження)
      if (device.state === 'no_adb') {
        return `
          <div class="${CARD}">
            ${cardHead('text-secondary', 'smartphone', name, device.ip)}
            <div class="flex items-center justify-between gap-space-sm pt-1">
              ${pill('secondary', 'Tailscale • ADB вимкнено')}
              <button class="connect-btn ${BTN_GHOST}" title="Підключіть телефон кабелем і запустіть: START.bat remote-pair"
                      data-ip="${device.ip}" data-port="${device.port}">Спробувати</button>
            </div>
          </div>`;
      }

      return `
        <div class="${CARD}">
          ${cardHead('text-primary', 'smartphone', name, `${device.ip}:${device.port}`)}
          <div class="flex items-center justify-between gap-space-sm pt-1">
            ${pill('primary', `● Online • ${{ connect: 'Wi-Fi', tailscale: 'Tailscale' }[device.kind] || 'LAN'}`)}
            <button class="connect-btn ${BTN_PRIMARY}" data-ip="${device.ip}" data-port="${device.port}">Підключити</button>
          </div>
        </div>`;
    }).join('');

    applyConnecting();
    container.querySelectorAll('.connect-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const button = e.currentTarget;
        connectTo(button.dataset.ip, parseInt(button.dataset.port, 10));
      });
    });

    // "Знайти порти" (живий хост без відомого порту:
    // шлемо порт 0 — бекенд підбере сам прощупом і перебором)
    container.querySelectorAll('.probe-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const ip = e.currentTarget.dataset.ip;
        connectTo(ip, 0, `Шукаю порти на ${ip}... (~20 с)`);
      });
    });

    // "Код": заповнюємо ручне спарювання і ставимо курсор на код
    container.querySelectorAll('.code-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const { ip, port } = e.currentTarget.dataset;
        document.getElementById('manual-ip').value = ip;
        document.getElementById('manual-port').value = port;
        setManualError(null);
        const code = document.getElementById('manual-code');
        code.value = '';
        document.getElementById('manual-section')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        code.focus();
        showToast('Введіть 6-значний код із «Бездротового налагодження» на телефоні');
      });
    });
  }

  // Підписка на події від Electron/Python
  if (api) {
    api.onDeviceFound((device) => {
      console.log('[Renderer] Device found:', device);
      const existingIndex = devices.findIndex(
        d => d.ip === device.ip && d.port === device.port && d.kind === device.kind
      );
      if (existingIndex >= 0) {
        devices[existingIndex] = device;
      } else {
        devices.push(device);
      }
      renderDeviceList();
    });

    // Контрольний знімок списку в кінці скану: замінює все, щоб UI показував
    // рівно те що знайшов бекенд (окремі device-found могли загубитись).
    if (api.onDeviceList) {
      api.onDeviceList((list) => {
        console.log('[Renderer] Device list snapshot:', list);
        if (Array.isArray(list)) {
          devices = list;
          renderDeviceList();
        }
      });
    }

    api.onScanProgress((data) => {
      if (data && data.done) setScanning(false);
    });

    api.onStatus((raw) => {
      // Телефон зайнятий іншою дією (напр. розблокуванням): бекенд запит відкинув, результату не буде
      const rejected = /^Already connecting to (.+?)\.\.\.$/.exec(raw);
      if (rejected) stopConnecting(rejected[1]);
      const text = tr(raw);
      const statusEl = document.getElementById('scan-status-text');
      const footerStatus = document.getElementById('footer-status');
      if (statusEl) statusEl.textContent = text;
      if (footerStatus) footerStatus.textContent = `Сесія: ${text}`;
    });

    api.onConnectResult((result) => {
      stopConnecting(result.ip);
      if (result.success) {
        hideError();
        const extra = result.scrcpy ? ' — відкриваю scrcpy...' : '';
        showToast(`✓ Підключено до ${result.name || result.ip + ':' + result.port}${extra}`);
      } else {
        showToast('✗ Не вдалося підключитись', true);
        showError(`Не вдалося підключитись до ${result.ip}${result.port ? ':' + result.port : ''}`,
                  tr(result.error) || 'Невідома помилка.');
      }
    });

    api.onPairResult((result) => {
      if (result.success) {
        hideError();
        showToast(`✓ Успішно спаровано з ${result.ip}:${result.port}!`);
      } else {
        stopConnecting(result.ip); // після успіху ще шукається порт — чекаємо connect-result
        showToast('✗ Парування не вдалося', true);
        showError(`Парування з ${result.ip}:${result.port} не вдалося`,
                  tr(result.error) || 'Перевірте код.');
      }
    });

    if (api.onError) {
      api.onError((err) => {
        console.error('[Python Error]', err);
        stopConnecting();
        showError('Помилка', tr((err && err.message) || String(err)));
      });
    }

    if (api.onUnlockResult) {
      api.onUnlockResult((r) => {
        if (!r) return;
        if (r.state === 'need_pin') {
          const wrong = !!r.wrong;
          if (r.kind) pinMode[r.ip] = r.kind;
          if (wrong) {
            pinNote[r.ip] = r.kind === 'swipe'
              ? 'Телефон досі заблокований — у нього є PIN, пароль чи ключ. Оберіть потрібний спосіб.'
              : (r.kind === 'pattern'
                ? 'Телефон досі заблокований — ключ не той або сітка не збігається. Спробуйте «Перевірити» / «Калібрувати».'
                : 'Телефон досі заблокований — невірний PIN чи пароль? Спробуйте ще раз.');
          } else if (/invalid/i.test(r.message || '')) {
            pinNote[r.ip] = { pin: 'PIN — від 4 до 16 цифр.', pattern: 'Ключ: мінімум 4 точки.' }[r.kind] || 'Некоректний пароль.';
          } else {
            pinNote[r.ip] = 'Як розблоковується телефон? Збережеться зашифрованим на цьому ПК.';
          }
          pinOpen.add(r.ip);
          renderRecent();
          if (wrong) showToast('✗ Не розблоковано', true);
        } else if (r.state === 'error') {
          showToast('✗ Не вдалося розблокувати', true);
          showError(`Не вдалося розблокувати ${r.ip}`,
                    /not reachable/i.test(r.message || '')
                      ? 'Телефон недоступний через ADB. Спершу підключіться. Після перезавантаження телефону перший раз PIN треба ввести на самому телефоні.'
                      : (tr(r.message) || 'Помилка ADB.'));
        } else {
          const text = { unlocked: '✓ Розблоковано', already: '✓ Телефон уже розблокований',
                         unknown: 'PIN надіслано (стан блокування не вдалося перевірити)' }[r.state] || r.message;
          showToast(`${text}: ${r.ip}${r.not_saved ? '. Спосіб розблокування не збережено: заблокуйте телефон і повторіть' : ''}`);
        }
      });
    }

    if (api.onGridTestResult) {
      api.onGridTestResult((r) => {
        if (!r) return;
        if (r.state === 'tapped') {
          showToast(r.source === 'calibrated'
            ? 'Торкнувся центральної точки (за калібруванням). Чи засвітилась вона на телефоні?'
            : 'Торкнувся центральної точки (типове місце). Не засвітилась — відкалібруйте.');
        } else if (r.state === 'already') {
          showToast('Телефон розблокований — заблокуйте його, щоб перевірити сітку', true);
        } else {
          showToast('✗ Не вдалося перевірити', true);
          showError(`Перевірка сітки ${r.ip}`, 'Телефон недоступний через ADB. Спершу підключіться.');
        }
      });
    }

    if (api.onCalibrateResult) {
      api.onCalibrateResult((r) => {
        if (!r) return;
        if (r.ok === null) {
          pinNote[r.ip] = 'Калібрування: на телефоні торкніться ЛІВОЇ ВЕРХНЬОЇ точки, потім ПРАВОЇ НИЖНЬОЇ (просто торкнутись, не малювати). 40 секунд.';
          pinOpen.add(r.ip);
          renderRecent();
          showToast('Торкніться на телефоні точок 1 і 9');
        } else if (r.ok) {
          pinNote[r.ip] = 'Сітку збережено. Намалюйте ключ і натисніть «Розблокувати».';
          renderRecent();
          showToast('✓ Сітку відкалібровано');
        } else {
          delete pinNote[r.ip];
          renderRecent();
          showToast('✗ Калібрування не вдалося', true);
          showError(`Калібрування ${r.ip} не вдалося`,
                    /not reachable/i.test(r.message || '')
                      ? 'Телефон недоступний через ADB. Спершу підключіться.'
                      : 'Не дочекався двох дотиків. Відкрийте сітку ключа на телефоні й торкніться лівої верхньої, потім правої нижньої точки.');
        }
      });
    }

    if (api.onHistory) {
      api.onHistory((list) => {
        // Пристрої, які щойно «забули» (ще можна скасувати), не повертаємо в список
        recent = (Array.isArray(list) ? list : []).filter(d => !pendingForget.has(d.ip));
        renderRecent();
        renderDeviceList(); // список «Знайдених» залежить від недавніх
      });
    }

    // Стан сесії scrcpy: обрив Wi-Fi -> автоперепідключення
    if (api.onSession) {
      api.onSession((info) => {
        const el = document.getElementById('link-status');
        const dot = document.getElementById('link-dot');
        if (!info) return;
        if (dot) {
          dot.className = 'w-2 h-2 rounded-full shrink-0 ' + ({
            reconnecting: 'bg-secondary', reconnected: 'bg-primary', lost: 'bg-error'
          }[info.state] || 'bg-primary');
        }
        if (info.state === 'reconnecting') {
          if (el) el.textContent = `Перепідключення (${info.attempt || 1})...`;
          showToast(`Зв'язок з ${info.ip} обірвався — перепідключаюсь...`, true);
        } else if (info.state === 'reconnected') {
          if (el) el.textContent = 'Перепідключено';
          showToast(`✓ Знову на зв'язку: ${info.ip}:${info.port}`);
        } else if (info.state === 'lost') {
          if (el) el.textContent = "Зв'язок втрачено";
          showError(`Телефон ${info.ip} не повернувся`,
                    'Перевірте Wi-Fi і Бездротове налагодження на телефоні, потім натисніть «Оновити».');
        }
      });
    }
  }

  // ---------- Оновлення з GitHub Releases ----------
  // Бекенд при старті лише перевіряє версію; качає — тільки після «Оновити».
  const upd = { info: null, busy: false, dismissed: false };
  const $ = (id) => document.getElementById(id);

  function setUpdateChip(text, title, highlight) {
    const chip = $('update-chip');
    if (!chip) return;
    $('update-chip-text').textContent = text;
    chip.title = title;
    chip.classList.remove('hidden');
    chip.classList.add('flex');
    chip.classList.toggle('text-primary', !!highlight);
    chip.classList.toggle('border-primary/40', !!highlight);
    chip.classList.toggle('text-on-surface-variant', !highlight);
    $('update-chip-icon').textContent = highlight ? 'system_update_alt' : 'update';
  }

  function showUpdateBanner(show) {
    const b = $('update-banner');
    toggleBlock(b, show);
  }

  function fmtMb(bytes) {
    return bytes ? `${(bytes / 1048576).toFixed(1)} МБ` : '';
  }

  function renderUpdate() {
    const i = upd.info;
    if (!i) return;
    const cur = i.current ? `v${i.current}` : 'v?';
    $('update-chip-icon')?.classList.remove('animate-spin');
    if (i.state === 'available') {
      setUpdateChip(`${cur} → v${i.latest}`, `Доступна версія v${i.latest} — натисніть, щоб оновити`, true);
      $('update-title').textContent = `Доступна нова версія v${i.latest}`;
      $('update-text').textContent = i.dev
        ? `Зараз ${cur}. Це робоча копія git — оновіть її командою git pull.`
        : `Зараз ${cur}. Програма скачає оновлення${i.size ? ' (' + fmtMb(i.size) + ')' : ''}, закриється і відкриється вже новою версією.`;
      $('update-install-btn').classList.toggle('hidden', !!i.dev);
      $('update-notes-btn').classList.toggle('hidden', !i.page);
      if (!upd.dismissed || i.manual) showUpdateBanner(true);
    } else if (i.state === 'latest') {
      setUpdateChip(cur, `Остання версія (${cur}). Натисніть, щоб перевірити ще раз`, false);
      showUpdateBanner(false);
      if (i.manual) showToast(`У вас остання версія (${cur})`);
    } else {
      setUpdateChip(cur, 'Не вдалося перевірити оновлення. Натисніть, щоб спробувати ще раз', false);
      if (i.manual) showToast('Не вдалося перевірити оновлення: немає зв’язку з GitHub', true);
    }
  }

  function setUpdateBusy(busy, label) {
    upd.busy = busy;
    const btn = $('update-install-btn');
    if (btn) btn.disabled = busy;
    btn?.classList.toggle('opacity-60', busy);
    $('update-install-text').textContent = label || 'Оновити';
    $('update-progress')?.classList.toggle('hidden', !busy);
  }

  $('update-chip')?.addEventListener('click', () => {
    if (upd.busy) return;
    if (upd.info && upd.info.state === 'available') {
      upd.dismissed = false;
      showUpdateBanner(true);
      return;
    }
    $('update-chip-icon').textContent = 'sync';
    $('update-chip-icon').classList.add('animate-spin');
    if (api && api.checkUpdate) api.checkUpdate();
  });

  $('update-close')?.addEventListener('click', () => {
    if (upd.busy) return;
    upd.dismissed = true;
    showUpdateBanner(false);
  });

  $('update-notes-btn')?.addEventListener('click', () => {
    if (upd.info && upd.info.page && api && api.openReleasePage) api.openReleasePage(upd.info.page);
  });

  $('update-install-btn')?.addEventListener('click', () => {
    if (upd.busy || !api || !api.installUpdate) return;
    setUpdateBusy(true, 'Завантаження…');
    $('update-progress-bar').style.width = '0%';
    api.installUpdate();
  });

  if (api && api.onUpdateInfo) {
    api.onUpdateInfo((info) => {
      upd.info = info || null;
      renderUpdate();
    });
    api.onUpdateProgress((p) => {
      const bar = $('update-progress-bar');
      if (p && p.percent >= 0) {
        if (bar) bar.style.width = `${p.percent}%`;
        $('update-install-text').textContent = `Завантаження ${p.percent}%`;
      } else if (p) {
        $('update-install-text').textContent = `Завантаження ${fmtMb(p.done)}`;
      }
    });
    api.onUpdateResult((r) => {
      if (!r) return;
      if (r.state === 'ready') {
        $('update-progress-bar').style.width = '100%';
        $('update-install-text').textContent = 'Перезапуск…';
        $('update-text').textContent = `Версію v${r.version} завантажено. Програма закриється і відкриється знову.`;
        setTimeout(() => { if (api) api.closeWindow(); }, 1200);
      } else if (r.state === 'latest') {
        setUpdateBusy(false);
        showUpdateBanner(false);
        showToast(`У вас остання версія (v${r.version})`);
      } else {
        setUpdateBusy(false);
        showError('Оновлення не вдалося', tr(r.message));
      }
    });
  }

  // ---------- Програма тунелю на телефоні (оновлення через ADB) ----------
  const phoneApps = {};  // ip -> {name, installed, latest, busy, text}

  function renderPhoneApps() {
    const box = $('phone-app-section');
    if (!box) return;
    const ips = Object.keys(phoneApps);
    if (!ips.length) { toggleBlock(box, false); return; }
    box.innerHTML = ips.map((ip) => {
      const a = phoneApps[ip];
      return `
        <div class="rounded-xl border border-primary/30 bg-primary-container/20 px-space-md py-space-sm flex items-center gap-space-sm">
          <span class="material-symbols-outlined text-primary text-[18px] shrink-0">system_update_alt</span>
          <div class="flex-1 min-w-0">
            <div class="text-label-md text-on-surface truncate">Програма на телефоні ${escapeHtml(a.name)}: v${escapeHtml(a.installed)} → v${escapeHtml(a.latest)}</div>
            <div class="text-body-sm text-on-surface-variant break-words select-text">${escapeHtml(a.text || 'Оновлення поставиться через ADB, на телефоні нічого натискати не треба.')}</div>
          </div>
          <button type="button" data-ip="${escapeHtml(ip)}" ${a.busy ? 'disabled' : ''}
                  class="phone-app-btn px-space-sm py-1 rounded-lg bg-primary-container text-on-primary-container text-label-md hover:bg-primary hover:text-on-primary transition-colors duration-150 flex items-center gap-1 shrink-0 ${a.busy ? 'opacity-60' : ''}">
            <span class="material-symbols-outlined text-[14px]">download</span>
            <span>${escapeHtml(a.button || 'Оновити')}</span>
          </button>
        </div>`;
    }).join('');
    toggleBlock(box, true);
    box.querySelectorAll('.phone-app-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const ip = btn.dataset.ip;
        const a = phoneApps[ip];
        if (!a || a.busy || !api || !api.updatePhoneApp) return;
        Object.assign(a, { busy: true, button: 'Завантаження…', text: '' });
        renderPhoneApps();
        api.updatePhoneApp(ip);
      });
    });
  }

  if (api && api.onPhoneAppInfo) {
    api.onPhoneAppInfo((i) => {
      if (!i || !i.ip || (phoneApps[i.ip] && phoneApps[i.ip].busy)) return;
      phoneApps[i.ip] = { name: i.name || i.ip, installed: i.installed, latest: i.latest };
      renderPhoneApps();
    });
    api.onPhoneAppProgress((p) => {
      const a = p && phoneApps[p.ip];
      if (!a) return;
      a.button = p.percent >= 100 ? 'Встановлення…' : p.percent >= 0 ? `Завантаження ${p.percent}%` : 'Завантаження…';
      renderPhoneApps();
    });
    api.onPhoneAppResult((r) => {
      const a = r && phoneApps[r.ip];
      if (!a) return;
      if (r.state === 'ok') {
        delete phoneApps[r.ip];
        showToast(`Програму на телефоні оновлено до v${r.version}`);
      } else {
        const texts = {
          signature: 'На телефоні стара збірка з іншим підписом. Видаліть програму на телефоні один раз і натисніть «Оновити» ще раз (спарювання для віддаленого режиму доведеться повторити).',
          downgrade: 'На телефоні вже новіша версія програми.',
          denied: 'Телефон не дозволив встановлення. Увімкніть «Встановлення через USB» у параметрах розробника (Xiaomi/Oppo) і спробуйте ще раз.',
        };
        Object.assign(a, { busy: false, button: 'Ще раз', text: texts[r.state] || tr(r.message) || 'Не вдалося оновити.' });
        if (r.state === 'downgrade') delete phoneApps[r.ip];
      }
      renderPhoneApps();
    });
  }

  // ---------- Власні relay-сервери (віддалений режим) ----------
  let relays = [];
  let relayOpen = false;
  const RELAY_STATE = {
    ok: { icon: 'check_circle', cls: 'text-primary', text: 'працює' },
    error: { icon: 'error', cls: 'text-error', text: 'не відповідає' },
    checking: { icon: 'sync', cls: 'text-on-surface-variant animate-spin', text: 'перевіряю…' },
    unknown: { icon: 'radio_button_unchecked', cls: 'text-on-surface-variant', text: '' },
  };

  // Видалення стирає і пароль сервера, тому бекенду кажемо через UNDO_MS, якщо не скасували
  const pendingRelayRemove = new Map(); // адреса -> таймер

  function commitRelayRemove(addr) {
    if (!pendingRelayRemove.has(addr)) return;
    clearTimeout(pendingRelayRemove.get(addr));
    pendingRelayRemove.delete(addr);
    relays = relays.filter((r) => r.address !== addr);
    if (api && api.relayRemove) api.relayRemove(addr);
  }

  function removeRelayWithUndo(addr) {
    pendingRelayRemove.set(addr, setTimeout(() => commitRelayRemove(addr), UNDO_MS));
    renderRelays();
    showUndo(`Сервер ${addr} видалено. На телефоні його видаляють окремо.`, () => {
      clearTimeout(pendingRelayRemove.get(addr));
      pendingRelayRemove.delete(addr);
      renderRelays();
    });
  }

  function renderRelays() {
    const list = document.getElementById('relay-list');
    const count = document.getElementById('relay-count');
    if (!list) return;
    const shown = relays.filter((r) => !pendingRelayRemove.has(r.address));
    if (count) count.textContent = shown.length ? `· ${shown.length}` : '';
    if (!shown.length) {
      list.innerHTML = '<div class="text-body-sm text-outline">Серверів немає. Віддалений режим працює лише напряму або через Tailscale.</div>';
      return;
    }
    list.innerHTML = shown.map((r) => {
      const st = RELAY_STATE[r.state] || RELAY_STATE.unknown;
      const tip = r.state === 'error' && r.msg ? tr(r.msg) : st.text;
      return `
        <div class="flex items-center gap-space-sm rounded-lg bg-surface-container-low border border-outline-variant px-space-sm py-1.5">
          <span class="material-symbols-outlined text-[16px] shrink-0 ${st.cls}" title="${escapeHtml(tip)}">${st.icon}</span>
          <span class="flex-1 min-w-0 font-mono text-mono-sm text-on-surface truncate select-text" title="${escapeHtml(r.address)}">${escapeHtml(r.address)}</span>
          ${r.hasKey ? '<span class="material-symbols-outlined text-[14px] text-on-surface-variant shrink-0" title="З паролем">lock</span>' : ''}
          <span class="text-label-sm shrink-0 ${r.state === 'error' ? 'text-error' : 'text-on-surface-variant'}">${escapeHtml(st.text)}</span>
          <button type="button" data-addr="${escapeHtml(r.address)}" title="Видалити" aria-label="Видалити ${escapeHtml(r.address)}"
                  class="relay-del-btn w-6 h-6 rounded-lg flex items-center justify-center text-on-surface-variant hover:bg-error-container hover:text-on-error-container transition-colors duration-150 shrink-0">
            <span class="material-symbols-outlined text-[14px]">delete</span>
          </button>
        </div>`;
    }).join('');
    list.querySelectorAll('.relay-del-btn').forEach((btn) => {
      btn.addEventListener('click', () => removeRelayWithUndo(btn.dataset.addr));
    });
  }

  function setRelayOpen(open) {
    relayOpen = open;
    toggleBlock(document.getElementById('relay-body'), open);
    document.getElementById('relay-toggle')?.setAttribute('aria-expanded', String(open));
    const caret = document.getElementById('relay-caret');
    if (caret) caret.style.transform = open ? 'rotate(180deg)' : '';
    if (open && api && api.relayList) api.relayList();  // свіжа перевірка кожного сервера
  }

  document.getElementById('relay-toggle')?.addEventListener('click', () => setRelayOpen(!relayOpen));

  function addRelay() {
    const addr = document.getElementById('relay-address');
    const key = document.getElementById('relay-key');
    if (!addr || !addr.value.trim() || !api || !api.relayAdd) return;
    // Сервер могли щойно видалити й додають знову: спершу видалення, інакше воно зітре новий
    for (const a of [...pendingRelayRemove.keys()]) commitRelayRemove(a);
    api.relayAdd(addr.value.trim(), key ? key.value.trim() : '');
    addr.value = '';
    if (key) key.value = '';
    showToast('Сервер додано. Щоб телефон отримав його, спаруйте телефон ще раз або додайте сервер у програмі на телефоні.');
  }
  document.getElementById('relay-add-btn')?.addEventListener('click', addRelay);
  ['relay-address', 'relay-key'].forEach((id) => {
    document.getElementById(id)?.addEventListener('keydown', (e) => { if (e.key === 'Enter') addRelay(); });
  });

  if (api && api.onRelays) {
    api.onRelays((list) => {
      relays = Array.isArray(list) ? list : [];
      renderRelays();
    });
    api.onRelayError((text) => showToast(`Неправильна адреса сервера: ${tr(text)}`, true));
    renderRelays();
    api.relayList();
  }

  // Кнопка "Показати/Сховати непідписані"
  document.getElementById('toggle-unsigned')?.addEventListener('change', (e) => {
    showUnsigned = e.currentTarget.checked;
    const netCards = document.querySelectorAll('#device-list > [data-kind="net"]');
    if (showUnsigned) {
      // Непідписані з'являються каскадом щоразу, коли їх показують
      devices.filter(d => d.kind === 'net').forEach(d => seenCards.delete(`${d.kind}|${d.ip}|${d.port}`));
      renderDeviceList();
    } else if (M && netCards.length) {
      M.fadeOut(netCards, renderDeviceList);
    } else {
      renderDeviceList();
    }
  });

  // Смужка й іконка сканування. Після кінця смужка не застигає на третині ширини
  // (виглядало як зависання), а плавно зникає; крутна іконка змінюється на галочку.
  function setScanning(on) {
    scanning = on;
    const bar = document.getElementById('scan-progress-bar');
    const track = bar && bar.parentElement;
    clearTimeout(setScanning.t);
    if (track) {
      track.style.transition = 'opacity 0.3s ease';
      track.style.opacity = on ? '1' : '0';
    }
    if (on) {
      bar?.classList.add('animate-scan-line');
    } else {
      // Біг смужки зупиняємо, коли вона вже невидима — без ривка назад
      setScanning.t = setTimeout(() => bar?.classList.remove('animate-scan-line'), 320);
    }
    updateSpinner();
  }

  // Іконка крутиться, поки йде пошук або підключення
  function updateSpinner() {
    const spinner = document.getElementById('scan-spinner');
    if (!spinner) return;
    const on = scanning || connecting.size > 0;
    spinner.classList.toggle('animate-spin', on);
    spinner.textContent = on ? 'sync' : 'check_circle';
  }

  // Кнопка оновлення сканування
  document.getElementById('rescan-btn')?.addEventListener('click', () => {
    const icon = document.getElementById('rescan-icon');
    const status = document.getElementById('scan-status-text');

    // Один повний оберт за клік (раніше — на пів оберту вперед і назад)
    if (icon && icon.animate && !(M && M.reduced)) {
      icon.animate([{ transform: 'rotate(0deg)' }, { transform: 'rotate(360deg)' }],
        { duration: 600, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' });
    }
    setScanning(true);
    if (status) status.textContent = 'Оновлення списку пристроїв…';

    devices = [];
    renderDeviceList();

    if (api) {
      api.scanDevices();
    }
  });

  // Window controls (Titlebar)
  document.getElementById('btn-minimize')?.addEventListener('click', () => {
    if (api) api.minimizeWindow();
  });

  document.getElementById('btn-close')?.addEventListener('click', () => {
    // Вікно закривають, поки ще можна було скасувати видалення — виконуємо зараз
    for (const ip of [...pendingForget.keys()]) commitForget(ip);
    for (const addr of [...pendingRelayRemove.keys()]) commitRelayRemove(addr);
    if (api) api.closeWindow();
  });

  // Ручне спарювання: підсвічуємо поточний крок (IP → Порт → Код)
  function setStep(step) {
    const counter = document.getElementById('stepper-count');
    if (counter) counter.textContent = String(step);
    document.querySelectorAll('#manual-section .step-label').forEach(label => {
      const active = parseInt(label.dataset.step, 10) === step;
      label.classList.toggle('text-primary', active);
      label.classList.toggle('text-on-surface-variant', !active);
      const num = label.querySelector('.step-num');
      if (num) {
        num.className = 'step-num w-4 h-4 rounded-full flex items-center justify-center text-[10px] font-bold ' +
          (active ? 'bg-primary-container text-on-primary-container' : 'bg-surface-container-highest text-on-surface-variant');
      }
    });
  }
  document.querySelectorAll('#manual-section .step-input').forEach(input => {
    input.addEventListener('focus', () => setStep(parseInt(input.dataset.step, 10)));
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') document.getElementById('manual-connect-btn')?.click();
    });
  });
  setStep(1);

  // Помилка поля форми: текст під полями і курсор у цьому полі (рамка червона, коли фокус піде)
  function setManualError(id, text) {
    const box = document.getElementById('manual-error');
    document.querySelectorAll('#manual-section .step-input').forEach((el) => {
      const bad = el.id === id;
      el.classList.toggle('border-error', bad);
      el.classList.toggle('border-outline-variant', !bad);
      if (bad) el.setAttribute('aria-invalid', 'true'); else el.removeAttribute('aria-invalid');
    });
    if (box) {
      box.textContent = text || '';
      box.classList.toggle('hidden', !text);
    }
    if (id) document.getElementById(id)?.focus();
  }

  // Цифри з крапками мають бути правильною IPv4; ім'я хоста (напр. Tailscale) теж приймаємо
  function validHost(host) {
    if (/^[\d.]+$/.test(host)) {
      const parts = host.split('.');
      return parts.length === 4 && parts.every((p) => /^\d{1,3}$/.test(p) && Number(p) <= 255);
    }
    return /^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$/i.test(host);
  }

  document.querySelectorAll('#manual-section .step-input').forEach((el) =>
    el.addEventListener('input', () => { setManualError(null); applyConnecting(); }));

  // Підключення вручну
  document.getElementById('manual-connect-btn')?.addEventListener('click', () => {
    const value = (id) => document.getElementById(id)?.value.trim() || '';
    const ip = value('manual-ip');
    const portStr = value('manual-port');
    const code = value('manual-code');
    const port = Number(portStr || 5555);

    if (!ip) return setManualError('manual-ip', 'Вкажіть IP-адресу телефону.');
    if (!validHost(ip)) return setManualError('manual-ip', 'Це не схоже на IP-адресу. Приклад: 192.168.1.100.');
    if (portStr && (!/^\d+$/.test(portStr) || port < 1 || port > 65535)) {
      return setManualError('manual-port', 'Порт — це число від 1 до 65535.');
    }
    if (code && !/^\d{6}$/.test(code)) {
      return setManualError('manual-code', 'Код спарювання — рівно 6 цифр. Без коду залиште поле порожнім.');
    }
    if (code && !portStr) {
      return setManualError('manual-port', 'Для спарювання вкажіть порт із вікна з кодом на телефоні.');
    }
    setManualError(null);
    if (code) pairWith(ip, port, code); else connectTo(ip, port);
  });

  // Початковий рендер списку
  renderDeviceList();
})();
