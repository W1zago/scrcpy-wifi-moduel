(() => {
  const api = window.electronAPI;

  if (!api) {
    console.error('Electron API is not available.');
  }

  // Стан застосунку
  let devices = [];
  let toastTimeout = null;
  // Непідписані (живі IP без даних ADB) сховані, поки юзер не попросить
  let showUnsigned = false;
  let recent = [];

  // Вибір якості пам'ятаємо між запусками
  const qualitySelect = document.getElementById('quality-select');
  try {
    const saved = localStorage.getItem('quality');
    if (qualitySelect && saved) qualitySelect.value = saved;
  } catch (e) { /* localStorage недоступний — не страшно */ }
  qualitySelect?.addEventListener('change', () => {
    try { localStorage.setItem('quality', qualitySelect.value); } catch (e) { /* ignore */ }
  });
  const quality = () => (qualitySelect ? qualitySelect.value : 'auto');

  function connectTo(ip, port, label) {
    hideError();
    showToast(label || `Підключення до ${ip}:${port}...`);
    if (api) api.connectDevice(ip, port, quality());
  }

  function pairWith(ip, port, code) {
    hideError();
    showToast(`Парування з ${ip}:${port}...`);
    if (api) api.pairDevice(ip, port, code, quality());
  }

  // Помилка лишається на екрані, поки її не закрили або не почали нову спробу
  function showError(title, text) {
    const banner = document.getElementById('error-banner');
    if (!banner) return;
    document.getElementById('error-title').textContent = title;
    document.getElementById('error-text').textContent = text || '';
    banner.classList.remove('hidden');
    banner.classList.add('flex');
  }

  function hideError() {
    const banner = document.getElementById('error-banner');
    if (!banner) return;
    banner.classList.add('hidden');
    banner.classList.remove('flex');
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
      section.classList.add('hidden');
      section.classList.remove('flex');
      list.innerHTML = '';
      return;
    }
    section.classList.remove('hidden');
    section.classList.add('flex');
    list.innerHTML = recent.map((raw) => {
      const d = escapeDevice(raw);
      return `
        <div class="card-in bg-surface-container border border-outline-variant rounded-xl px-space-md py-space-sm flex items-center justify-between gap-space-sm">
          <div class="flex items-center gap-space-sm min-w-0">
            <div class="w-8 h-8 rounded-lg bg-surface-container-high border border-outline-variant flex items-center justify-center text-on-surface-variant shrink-0">
              <span class="material-symbols-outlined text-[18px]">smartphone</span>
            </div>
            <div class="flex flex-col min-w-0">
              <span class="text-body-md font-medium text-on-surface truncate">${d.name || 'Android Device'}</span>
              <span class="font-mono text-mono-sm text-on-surface-variant truncate">${d.ip}:${d.port} <span class="font-sans text-label-sm">• ${escapeHtml(timeAgo(raw.last_connected))}</span></span>
            </div>
          </div>
          <div class="flex items-center gap-space-xs shrink-0">
            <button class="forget-btn px-space-sm py-1 rounded-lg text-label-md text-error hover:bg-error-container/20 transition-colors duration-150" title="Забути пристрій" data-ip="${d.ip}">Забути</button>
            <button class="recent-connect-btn px-space-md py-1.5 rounded-lg bg-primary-container text-on-primary-container text-label-md font-medium hover:bg-primary transition-colors duration-150"
                    data-ip="${d.ip}" data-port="${d.port}">Підключити</button>
          </div>
        </div>`;
    }).join('');

    list.querySelectorAll('.recent-connect-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const { ip, port } = e.currentTarget.dataset;
        // Якщо порт змінився (перезавантаження телефону) — бекенд підбере новий сам
        connectTo(ip, parseInt(port, 10), `Підключення до ${ip}... (порт підберу, якщо змінився)`);
      });
    });
    list.querySelectorAll('.forget-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const ip = e.currentTarget.dataset.ip;
        recent = recent.filter(d => d.ip !== ip);
        renderRecent();
        if (api && api.forgetDevice) api.forgetDevice(ip);
      });
    });
  }

  // Helper: Toast повідомлення
  function showToast(text, isError = false) {
    const toast = document.getElementById('toast');
    const toastText = document.getElementById('toast-text');
    if (!toast || !toastText) return;

    toastText.textContent = text;
    toast.firstElementChild.className = isError
      ? 'soft-shadow px-space-md py-1.5 rounded-xl bg-surface-container-high border border-error/40 text-error text-label-md flex items-center gap-2'
      : 'soft-shadow px-space-md py-1.5 rounded-xl bg-surface-container-high border border-outline-variant text-on-surface text-label-md flex items-center gap-2';

    toast.classList.remove('opacity-0', 'translate-y-2');
    toast.classList.add('opacity-100', 'translate-y-0');

    clearTimeout(toastTimeout);
    toastTimeout = setTimeout(() => {
      toast.classList.remove('opacity-100', 'translate-y-0');
      toast.classList.add('opacity-0', 'translate-y-2');
    }, 2800);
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

  function renderDeviceList() {
    const container = document.getElementById('device-list');
    const noDevicesMsg = document.getElementById('no-devices-msg');
    const countLabel = document.getElementById('device-count-label');
    const toggleLabel = document.getElementById('toggle-unsigned-label');
    const toggleBox = document.getElementById('toggle-unsigned');
    const toggleText = document.getElementById('toggle-unsigned-text');

    const signed = devices.filter(d => d.kind !== 'net');
    const unsigned = devices.filter(d => d.kind === 'net');
    const visible = showUnsigned ? devices : signed;

    if (countLabel) {
      countLabel.textContent = signed.length ? `Знайдені пристрої (${signed.length})` : 'Знайдені пристрої';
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
          <div class="${CARD}">
            ${cardHead('text-on-surface-variant', 'lan', device.ip, 'порт невідомий', true)}
            <div class="flex items-center justify-between gap-space-sm pt-1">
              ${pill('neutral', 'Знайдемо самі (~15с)')}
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

      return `
        <div class="${CARD}">
          ${cardHead('text-primary', 'smartphone', name, `${device.ip}:${device.port}`)}
          <div class="flex items-center justify-between gap-space-sm pt-1">
            ${pill('primary', `● Online • ${device.kind === 'connect' ? 'Wi-Fi' : 'LAN'}`)}
            <button class="connect-btn ${BTN_PRIMARY}" data-ip="${device.ip}" data-port="${device.port}">Підключити</button>
          </div>
        </div>`;
    }).join('');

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
        connectTo(ip, 0, `Шукаю порти на ${ip}... (до ~20с)`);
      });
    });

    // "Код": заповнюємо ручне спарювання і ставимо курсор на код
    container.querySelectorAll('.code-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const { ip, port } = e.currentTarget.dataset;
        document.getElementById('manual-ip').value = ip;
        document.getElementById('manual-port').value = port;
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
      const bar = document.getElementById('scan-progress-bar');
      if (data && data.done) {
        if (bar) bar.classList.remove('animate-scan-line');
        document.getElementById('scan-spinner')?.classList.remove('animate-spin');
      }
    });

    api.onStatus((text) => {
      const statusEl = document.getElementById('scan-status-text');
      const footerStatus = document.getElementById('footer-status');
      if (statusEl) statusEl.textContent = text;
      if (footerStatus) footerStatus.textContent = `Сесія: ${text}`;
    });

    api.onConnectResult((result) => {
      if (result.success) {
        hideError();
        const extra = result.scrcpy ? ' — відкриваю scrcpy...' : '';
        showToast(`✓ Підключено до ${result.name || result.ip + ':' + result.port}${extra}`);
      } else {
        showToast('✗ Не вдалося підключитись', true);
        showError(`Не вдалося підключитись до ${result.ip}${result.port ? ':' + result.port : ''}`,
                  result.error || 'Невідома помилка.');
      }
    });

    api.onPairResult((result) => {
      if (result.success) {
        hideError();
        showToast(`✓ Успішно спаровано з ${result.ip}:${result.port}!`);
      } else {
        showToast('✗ Парування не вдалося', true);
        showError(`Парування з ${result.ip}:${result.port} не вдалося`,
                  result.error || 'Перевірте код.');
      }
    });

    if (api.onError) {
      api.onError((err) => {
        console.error('[Python Error]', err);
        showError('Помилка', (err && err.message) || String(err));
      });
    }

    if (api.onHistory) {
      api.onHistory((list) => {
        recent = Array.isArray(list) ? list : [];
        renderRecent();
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

  // Кнопка "Показати/Сховати непідписані"
  document.getElementById('toggle-unsigned')?.addEventListener('change', (e) => {
    showUnsigned = e.currentTarget.checked;
    renderDeviceList();
  });

  // Кнопка оновлення сканування
  document.getElementById('rescan-btn')?.addEventListener('click', () => {
    const icon = document.getElementById('rescan-icon');
    const bar = document.getElementById('scan-progress-bar');
    const status = document.getElementById('scan-status-text');

    if (icon) icon.classList.add('rotate-180');
    if (bar) bar.classList.add('animate-scan-line');
    document.getElementById('scan-spinner')?.classList.add('animate-spin');
    if (status) status.textContent = 'Оновлення списку пристроїв…';

    devices = [];
    renderDeviceList();

    if (api) {
      api.scanDevices();
    }

    setTimeout(() => {
      if (icon) icon.classList.remove('rotate-180');
    }, 600);
  });

  // Window controls (Titlebar)
  document.getElementById('btn-minimize')?.addEventListener('click', () => {
    if (api) api.minimizeWindow();
  });

  document.getElementById('btn-maximize')?.addEventListener('click', () => {
    if (api) api.maximizeWindow();
  });

  document.getElementById('btn-close')?.addEventListener('click', () => {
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

  // Підключення вручну
  document.getElementById('manual-connect-btn')?.addEventListener('click', () => {
    const ip = document.getElementById('manual-ip')?.value.trim();
    const portStr = document.getElementById('manual-port')?.value.trim() || '5555';
    const code = document.getElementById('manual-code')?.value.trim();
    const port = parseInt(portStr, 10);

    if (!ip) {
      showToast('Вкажіть IP-адресу', true);
      document.getElementById('manual-ip')?.focus();
      return;
    }

    if (code && code.length >= 6) {
      pairWith(ip, port, code);
    } else {
      connectTo(ip, port);
    }
  });

  // Початковий рендер списку
  renderDeviceList();
})();
