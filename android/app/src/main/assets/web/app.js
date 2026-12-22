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
    M.clickPulse('#copy-btn, #save-pair-btn, #relay-add-btn');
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

  // Повідомлення внизу екрана. Системний тост на Android 12+ обрізає текст до двох рядків,
  // а тут видно весь. action: { label, onClick, ms } — кнопка дії; інакше кнопка закриття.
  function notice(text, { error = false, action = null } = {}) {
    const box = $('notices');
    const row = document.createElement('div');
    row.className = 'card-in soft-shadow pointer-events-auto w-full flex items-center gap-space-sm rounded-xl border bg-surface-container-high pl-space-md ' +
      (error ? 'border-error/40 text-error' : 'border-outline-variant text-on-surface');
    const label = document.createElement('span');
    label.className = 'flex-1 min-w-0 py-3 text-body-sm break-words';
    label.textContent = text;
    const btn = document.createElement('button');
    btn.type = 'button';
    const close = () => { clearTimeout(timer); row.remove(); };
    if (action) {
      btn.className = 'shrink-0 min-h-12 px-space-md text-label-md text-primary';
      btn.textContent = action.label;
      btn.addEventListener('click', () => { close(); action.onClick(); });
    } else {
      btn.className = 'shrink-0 w-12 h-12 flex items-center justify-center text-on-surface-variant';
      btn.setAttribute('aria-label', t.close || 'Close');
      const icon = document.createElement('span');
      icon.className = 'material-symbols-outlined text-[18px]';
      icon.textContent = 'close';
      btn.append(icon);
      btn.addEventListener('click', close);
      // Звичайних повідомлень — не більше двох; рядки зі «Скасувати» не витісняємо
      row.dataset.plain = '1';
      const plain = box.querySelectorAll('[data-plain]');
      if (plain.length > 1) plain[0].remove();
    }
    const timer = setTimeout(close, action ? action.ms : Math.min(12000, 4000 + text.length * 50));
    row.append(label, btn);
    box.append(row);
  }

  // Видалення сервера стирає і його пароль, тому виконуємо через UNDO_MS, якщо не скасували
  const UNDO_MS = 6000;
  const relayRemovals = new Map(); // адреса -> таймер
  let relays = [];

  function commitRelayRemoval(address) {
    if (!relayRemovals.has(address)) return;
    clearTimeout(relayRemovals.get(address));
    relayRemovals.delete(address);
    relays = relays.filter((r) => r.address !== address);
    if (bridge) bridge.removeRelay(address);
  }
  function commitRelayRemovals() {
    [...relayRemovals.keys()].forEach(commitRelayRemoval);
  }

  function removeRelay(address) {
    relayRemovals.set(address, setTimeout(() => commitRelayRemoval(address), UNDO_MS));
    renderRelays(relays);
    notice((t.relay_removed || '%1$s').replace('%1$s', () => address), { action: {
      label: t.undo || 'Undo',
      ms: UNDO_MS,
      onClick: () => {
        clearTimeout(relayRemovals.get(address));
        relayRemovals.delete(address);
        renderRelays(relays);
      },
    } });
  }

  // Список relay-серверів: рядки будуються з DOM-вузлів (адреси — тільки textContent)
  let relaysKey = '';
  function renderRelays(all) {
    relays = all;
    const list = all.filter((r) => !relayRemovals.has(r.address));
    const key = JSON.stringify(list) + (t.relay_remove || '');
    if (key === relaysKey) return;  // render() кличеться часто — не перемальовуємо дарма
    relaysKey = key;
    const box = $('relay-list');
    box.replaceChildren();
    list.forEach((r) => {
      const row = document.createElement('div');
      row.className = 'flex items-center justify-between gap-space-sm bg-surface-container-low border border-outline-variant rounded-lg pl-3';
      const left = document.createElement('div');
      left.className = 'flex items-center gap-space-sm min-w-0 py-2';
      const icon = document.createElement('span');
      icon.className = 'material-symbols-outlined text-[18px] shrink-0 ' + (r.hasKey ? 'text-primary' : 'text-on-surface-variant');
      icon.textContent = r.hasKey ? 'lock' : 'lock_open';
      icon.title = r.hasKey ? (t.relay_key_set || '') : '';
      const addr = document.createElement('span');
      addr.className = 'font-mono text-mono-sm text-on-surface break-all select-text';
      addr.textContent = r.address;
      left.append(icon, addr);
      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'w-12 h-12 flex items-center justify-center text-on-surface-variant hover:text-error transition-colors duration-150 shrink-0';
      del.title = t.relay_remove || '';
      del.setAttribute('aria-label', t.relay_remove || 'Remove');
      const delIcon = document.createElement('span');
      delIcon.className = 'material-symbols-outlined text-[18px]';
      delIcon.textContent = 'delete';
      del.append(delIcon);
      del.addEventListener('click', () => removeRelay(r.address));
      row.append(left, del);
      box.append(row);
    });
    show($('relay-empty'), list.length === 0, 'block');
  }

  const App = {
    i18n(map) {
      t = map || {};
      document.documentElement.lang = t.lang || 'uk';
      document.querySelectorAll('[data-i18n]').forEach((el) => {
        const v = t[el.dataset.i18n];
        if (v) el.textContent = v;
      });
      if (t.relay_key_hint) $('relay-key').placeholder = t.relay_key_hint;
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
      renderRelays(s.relays || []);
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

    relayAdded() {
      $('relay-address').value = '';
      $('relay-key').value = '';
    },

    pairSaved() {
      $('pair-input').value = '';
      setPairStep(1);
    },

    // Повідомлення внизу екрана: { text, error }
    notify(m) {
      notice(m.text || '', { error: !!m.error });
    },
  };
  window.App = App;

  const addRelay = () => {
    const addr = $('relay-address').value.trim();
    if (!addr || !bridge) return;
    // Сервер могли щойно видалити й додають знову: спершу видалення, інакше воно зітре новий
    commitRelayRemovals();
    bridge.addRelay(addr, $('relay-key').value.trim());
  };
  $('relay-add-btn').addEventListener('click', addRelay);
  $('relay-address').addEventListener('keydown', (e) => { if (e.key === 'Enter') addRelay(); });
  $('relay-key').addEventListener('keydown', (e) => { if (e.key === 'Enter') addRelay(); });
  // Програму згортають, поки ще можна було скасувати видалення, — виконуємо зараз
  document.addEventListener('visibilitychange', () => { if (document.hidden) commitRelayRemovals(); });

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
      how_to: 'Ця програма потрібна, лише якщо у вас є власний сервер (relay) або ПК із публічною адресою. Якщо на телефоні й ПК є Tailscale, вона не потрібна: увімкніть Tailscale і запустіть на ПК START.bat remote. Для цієї програми запустіть на ПК START.bat remote --tunnel-app і натисніть «Підключити тунель».' });
    App.render({ paired: true, state: 'CONNECTED', pill: 'ПІДКЛЮЧЕНО', pcName: 'DESKTOP-WORK',
      stateText: 'Підключено до DESKTOP-WORK через 192.168.1.12', address: '192.168.1.12:8443',
      toggleText: 'Відключити тунель', showTraffic: true, active: 2, up: '142.8 MB', down: '18.4 MB',
      adbState: 'ok', adbText: 'ADB готовий • порт 5555 слухає', showBattery: true,
      relays: [{ address: 'my-vps.example.com:29556', hasKey: true }] });
  }
})();
