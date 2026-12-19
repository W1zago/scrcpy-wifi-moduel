// Екран Android-тунелю. Стан і всі тексти (вже перекладені) приходять з
// MainActivity.kt через App.i18n(...) / App.render(...); дії йдуть назад
// через window.AndroidBridge. Дані вставляються тільки як textContent.
(() => {
  const bridge = window.AndroidBridge || null;
  const $ = (id) => document.getElementById(id);
  let t = {};
  // Анімації (motion.js, порти з reactbits.dev); без нього екран працює як раніше
  const M = window.Motion || null;
  const setNum = (el, text) => (M ? M.countText(el, text) : (el.textContent = text));
  if (M) {
    M.clickSpark('#copy-btn, #save-pair-btn');
    M.blurText($('app-title'));
    M.staggerCards();
  }

  const PILL = {
    CONNECTED: { box: 'bg-primary-container/15 border-primary/30 text-primary', dot: 'bg-primary' },
    CONNECTING: { box: 'bg-tertiary-container/15 border-tertiary/30 text-tertiary', dot: 'bg-tertiary animate-pulse' },
    RETRYING: { box: 'bg-secondary-container/30 border-secondary/30 text-secondary', dot: 'bg-secondary animate-pulse' },
    STOPPED: { box: 'bg-surface-container-high border-outline-variant text-on-surface-variant', dot: 'bg-outline' },
  };
  const ADB = {
    ok: { dot: 'bg-primary', icon: 'check_circle', color: 'text-primary' },
    missing: { dot: 'bg-error', icon: 'error', color: 'text-error' },
    checking: { dot: 'bg-outline', icon: 'sync', color: 'text-on-surface-variant animate-spin' },
  };
  const BTN_PRIMARY = 'bg-primary-container hover:bg-primary text-on-primary-container border-primary/20';

  function show(el, visible, display = 'flex') {
    el.classList.toggle('hidden', !visible);
    el.classList.toggle(display, visible);
  }

  function setPairStep(step) {
    [1, 2].forEach((n) => {
      const el = $(`pair-step-${n}`);
      const active = n === step;
      el.className = 'flex items-center gap-1.5 ' + (active ? 'text-primary' : 'text-on-surface-variant');
      el.querySelector('.step-num').className =
        'step-num w-5 h-5 rounded-full border flex items-center justify-center font-mono text-mono-sm ' +
        (active ? 'bg-primary-container/20 border-primary/40' : 'bg-surface-container-high border-outline-variant');
    });
  }

  const App = {
    i18n(map) {
      t = map || {};
      document.documentElement.lang = t.lang || 'uk';
      document.querySelectorAll('[data-i18n]').forEach((el) => {
        const v = t[el.dataset.i18n];
        if (v) el.textContent = v;
      });
    },

    render(s) {
      const pill = PILL[s.state] || PILL.STOPPED;
      $('status-pill').className = `inline-flex items-center gap-1.5 px-3 py-1 rounded-full border text-label-sm ${pill.box}`;
      $('status-dot').className = `w-2 h-2 rounded-full ${pill.dot}`;
      $('status-pill-text').textContent = s.pill || '';

      $('pc-name').textContent = s.paired ? s.pcName : (t.not_paired_title || '');
      $('state-text').textContent = s.paired ? (s.stateText || '') : '';
      $('pc-address').textContent = s.address || '';
      show($('address-row'), !!s.paired);
      $('not-paired').textContent = s.notPaired || '';
      show($('not-paired'), !s.paired, 'block');

      const running = s.state !== 'STOPPED';
      const btn = $('tunnel-toggle-btn');
      btn.className = 'w-full font-medium text-title-md py-3 px-space-md rounded-xl border transition-colors duration-150 flex items-center justify-center gap-space-sm ' +
        BTN_PRIMARY;
      btn.disabled = !s.paired;
      $('tunnel-toggle-icon').textContent = running ? 'link_off' : 'link';
      $('tunnel-toggle-text').textContent = s.toggleText || '';

      show($('traffic-card'), !!s.showTraffic);
      setNum($('traffic-active'), String(s.active ?? 0));
      setNum($('traffic-up'), s.up || '0 B');
      setNum($('traffic-down'), s.down || '0 B');

      const adb = ADB[s.adbState] || ADB.checking;
      $('adb-dot').className = `w-2.5 h-2.5 rounded-full shrink-0 ${adb.dot}`;
      $('adb-icon').className = `material-symbols-outlined text-[20px] shrink-0 ${adb.color}`;
      $('adb-icon').textContent = adb.icon;
      $('adb-text').textContent = s.adbText || '';

      show($('battery-btn'), !!s.showBattery);
    },

    // Оновлення програми: стан і тексти — з MainActivity.sendUpdate()
    update(u) {
      $('version-text').textContent = u.version || '';
      $('version-btn').title = u.checkText || '';
      $('update-title').textContent = u.title || '';
      $('update-text').textContent = u.error || u.text || '';
      $('update-text').className = 'text-body-sm ' + (u.error ? 'text-error' : 'text-on-surface');
      $('update-note').textContent = u.note || '';
      show($('update-card'), !!(u.available || u.error));
      const btn = $('update-btn');
      btn.disabled = !!u.busy;
      btn.classList.toggle('opacity-60', !!u.busy);
      show(btn, !!u.available);
      $('update-btn-text').textContent = u.busy ? (u.busyText || '') : (u.button || '');
      show($('update-progress'), !!u.busy, 'block');
      $('update-progress-bar').style.width = `${Math.max(0, u.percent ?? 0)}%`;
    },

    pairSaved() {
      $('pair-input').value = '';
      setPairStep(1);
    },
  };
  window.App = App;

  $('tunnel-toggle-btn').addEventListener('click', () => bridge && bridge.toggle());
  $('battery-btn').addEventListener('click', () => bridge && bridge.openBatterySettings());
  $('update-btn').addEventListener('click', () => bridge && bridge.installUpdate());
  $('version-btn').addEventListener('click', () => bridge && bridge.checkUpdate());

  $('copy-btn').addEventListener('click', () => {
    const text = $('pc-address').textContent.trim();
    if (bridge) bridge.copy(text);
    $('copy-label').textContent = t.copied || '✓';
    setTimeout(() => { $('copy-label').textContent = t.copy || ''; }, 1800);
  });

  const input = $('pair-input');
  input.addEventListener('input', () => setPairStep(input.value.trim() ? 2 : 1));
  const save = () => { if (bridge) bridge.savePairing(input.value.trim()); };
  $('save-pair-btn').addEventListener('click', save);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') save(); });
  setPairStep(1);

  if (bridge) {
    bridge.ready();
  } else {
    // Перегляд у звичайному браузері (без телефона): демо-стан
    App.i18n({ not_paired_title: 'Не спарено', copy: 'Копіювати', copied: 'Скопійовано',
      how_to: 'На ПК запустіть START.bat remote, потім натисніть «Підключити тунель» тут.' });
    App.render({ paired: true, state: 'CONNECTED', pill: 'ПІДКЛЮЧЕНО', pcName: 'DESKTOP-WORK',
      stateText: 'Підключено до DESKTOP-WORK через 192.168.1.12', address: '192.168.1.12:8443',
      toggleText: 'Відключити тунель', showTraffic: true, active: 2, up: '142.8 MB', down: '18.4 MB',
      adbState: 'ok', adbText: 'ADB готовий • порт 5555 слухає', showBattery: true });
  }
})();
