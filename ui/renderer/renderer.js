(() => {
  const api = window.electronAPI;

  if (!api) {
    console.error('Electron API is not available.');
  }

  // Стан застосунку
  let devices = [];
  const openPairDrawers = new Set();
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
        <div class="device-card-lift bg-card rounded-lg border border-bordercol px-3.5 py-2.5 flex items-center justify-between gap-3">
          <div class="flex items-center gap-3 min-w-0">
            <div class="w-8 h-8 rounded-lg bg-indigo-500/10 border border-indigo-500/20 text-accent-light flex items-center justify-center shrink-0">
              <span class="material-symbols-outlined text-[18px]">history</span>
            </div>
            <div class="flex flex-col min-w-0">
              <span class="text-sm font-semibold text-white truncate">${d.name || 'Android Device'}</span>
              <span class="text-xs font-mono text-dim">${d.ip}:${d.port} <span class="font-sans">• ${escapeHtml(timeAgo(raw.last_connected))}</span></span>
            </div>
          </div>
          <div class="flex items-center gap-1.5 shrink-0">
            <button class="forget-btn no-drag w-8 h-8 rounded-md text-dim hover:text-white hover:bg-white/5 flex items-center justify-center" title="Забути пристрій" data-ip="${d.ip}">
              <span class="material-symbols-outlined text-[16px]">delete</span>
            </button>
            <button class="recent-connect-btn no-drag h-8 px-3 rounded-md bg-accent hover:bg-accent-hover text-white text-xs font-semibold flex items-center gap-1.5 transition-all active:scale-95"
                    data-ip="${d.ip}" data-port="${d.port}">
              <span>Підключити</span>
              <span class="material-symbols-outlined text-[15px]">bolt</span>
            </button>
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
      ? 'px-3.5 py-1.5 rounded-md bg-card border border-danger/50 text-red-300 text-xs font-medium shadow-xl flex items-center gap-2'
      : 'px-3.5 py-1.5 rounded-md bg-card border border-bordercol text-white text-xs font-medium shadow-xl flex items-center gap-2';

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
  function renderDeviceList() {
    const container = document.getElementById('device-list');
    const noDevicesMsg = document.getElementById('no-devices-msg');
    const countLabel = document.getElementById('device-count-label');
    const toggleBtn = document.getElementById('toggle-unsigned-btn');
    const toggleText = document.getElementById('toggle-unsigned-text');
    const toggleIcon = document.getElementById('toggle-unsigned-icon');

    const signed = devices.filter(d => d.kind !== 'net');
    const unsigned = devices.filter(d => d.kind === 'net');
    const visible = showUnsigned ? devices : signed;

    if (countLabel) {
      countLabel.textContent = `Знайдені пристрої (${signed.length})`;
    }

    // Кнопка "Показати непідписані" — тільки коли такі є
    if (toggleBtn) {
      if (unsigned.length > 0) {
        toggleBtn.classList.remove('hidden');
        toggleBtn.classList.add('flex');
        if (toggleText) {
          toggleText.textContent = showUnsigned
            ? `Сховати непідписані (${unsigned.length})`
            : `Показати непідписані пристрої (${unsigned.length})`;
        }
        if (toggleIcon) toggleIcon.textContent = showUnsigned ? 'visibility_off' : 'visibility';
      } else {
        toggleBtn.classList.add('hidden');
        toggleBtn.classList.remove('flex');
        showUnsigned = false;
      }
    }

    if (visible.length === 0) {
      if (noDevicesMsg) noDevicesMsg.classList.remove('hidden');
      if (container) container.innerHTML = '';
      return;
    }

    if (noDevicesMsg) noDevicesMsg.classList.add('hidden');

    container.innerHTML = visible.map((rawDevice, index) => {
      // name/ip/port приходять з мережі (mDNS) — екрануємо перед вставкою в innerHTML
      const device = escapeDevice(rawDevice);
      const isPairing = device.kind === 'pair';
      const drawerOpen = openPairDrawers.has(index);

      if (device.kind === 'net') {
        return `
        <div class="device-card-lift bg-card rounded-lg border border-bordercol p-3.5 flex items-center justify-between gap-3">
          <div class="flex items-center gap-3 min-w-0">
            <div class="w-9 h-9 rounded-lg bg-white/5 border border-bordercol text-dim flex items-center justify-center shrink-0">
              <span class="material-symbols-outlined text-[20px]">lan</span>
            </div>
            <div class="flex flex-col min-w-0">
              <div class="flex items-center gap-2">
                <span class="text-sm font-semibold text-white truncate font-mono">${device.ip}</span>
                <span class="px-1.5 py-0.2 rounded text-[10px] font-mono bg-white/5 text-dim border border-bordercol">IP</span>
              </div>
              <div class="flex items-center gap-2 text-xs text-dim mt-0.5 font-sans">
                <span>Порт невідомий — знайдемо самі (~15с)</span>
              </div>
            </div>
          </div>
          <button class="probe-btn no-drag h-8 px-3 rounded-md bg-white/5 hover:bg-white/10 border border-bordercol text-white text-xs font-semibold flex items-center gap-1.5 transition-all active:scale-95 shrink-0"
                  data-ip="${device.ip}">
            <span>Знайти порти</span>
            <span class="material-symbols-outlined text-[15px]">radar</span>
          </button>
        </div>
      `;
      }

      if (isPairing) {
        return `
          <div class="device-card-lift bg-card rounded-lg border border-bordercol flex flex-col overflow-hidden">
            <div class="p-3.5 flex items-center justify-between gap-3">
              <div class="flex items-center gap-3 min-w-0">
                <div class="w-9 h-9 rounded-lg bg-indigo-500/10 border border-indigo-500/20 text-accent-light flex items-center justify-center shrink-0">
                  <span class="material-symbols-outlined text-[20px]">pin</span>
                </div>
                <div class="flex flex-col min-w-0">
                  <div class="flex items-center gap-2">
                    <span class="text-sm font-semibold text-white truncate">${device.name || 'Android Device'}</span>
                    <span class="px-1.5 py-0.2 rounded text-[10px] font-mono bg-amber-500/10 text-amber-300 border border-amber-500/20">Парування</span>
                  </div>
                  <div class="flex items-center gap-2 text-xs font-mono text-dim mt-0.5">
                    <span>${device.ip}:${device.port}</span>
                    <span>•</span>
                    <span class="text-dim font-sans">Потрібен код підключення</span>
                  </div>
                </div>
              </div>
              <button class="toggle-pair-btn no-drag h-8 px-2.5 rounded-md bg-white/5 hover:bg-white/10 border border-bordercol text-white text-xs font-medium flex items-center gap-1 transition-colors active:scale-95 shrink-0" data-index="${index}">
                <span>Код</span>
                <span class="material-symbols-outlined text-[16px] transition-transform duration-200 ${drawerOpen ? 'rotate-180' : ''}">expand_more</span>
              </button>
            </div>

            <div class="overflow-hidden transition-all duration-200 ease-out bg-app/60 border-t ${drawerOpen ? 'max-h-40 border-bordercol-subtle' : 'max-h-0 border-transparent'}">
              <div class="p-3.5 flex flex-col gap-2.5">
                <div class="flex items-center justify-between text-xs text-dim">
                  <span>Введіть 6-значний код із «Бездротового налагодження»:</span>
                  <span class="text-[11px] font-mono text-accent-light">порт: ${device.port}</span>
                </div>
                <div class="flex items-center gap-2">
                  <input class="pair-code-input no-drag flex-1 h-8 px-3 rounded-md bg-card border border-bordercol text-white font-mono text-xs tracking-widest focus:outline-none focus:border-accent text-center"
                         maxlength="6" placeholder="000000" type="text" data-index="${index}">
                  <button class="submit-pair-btn no-drag h-8 px-3.5 rounded-md bg-accent hover:bg-accent-hover text-white text-xs font-semibold transition-all active:scale-95 shrink-0 flex items-center gap-1"
                          data-ip="${device.ip}" data-port="${device.port}" data-index="${index}">
                    <span class="material-symbols-outlined text-[14px]">link</span>
                    <span>Спарувати</span>
                  </button>
                </div>
              </div>
            </div>
          </div>
        `;

      }

      return `
        <div class="device-card-lift bg-card rounded-lg border border-bordercol p-3.5 flex items-center justify-between gap-3">
          <div class="flex items-center gap-3 min-w-0">
            <div class="w-9 h-9 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-success flex items-center justify-center shrink-0">
              <span class="material-symbols-outlined text-[20px]">smartphone</span>
            </div>
            <div class="flex flex-col min-w-0">
              <div class="flex items-center gap-2">
                <span class="text-sm font-semibold text-white truncate">${device.name || 'Android Device'}</span>
                <span class="px-1.5 py-0.2 rounded text-[10px] font-mono bg-white/5 text-dim border border-bordercol">${device.kind === 'connect' ? 'Wi-Fi' : 'LAN'}</span>
              </div>
              <div class="flex items-center gap-2 text-xs font-mono text-dim mt-0.5">
                <span>${device.ip}:${device.port}</span>
                <span>•</span>
                <span class="text-success flex items-center gap-1 font-sans">
                  <span class="w-1.5 h-1.5 rounded-full bg-success"></span>
                  Online
                </span>
              </div>
            </div>
          </div>
          <button class="connect-btn no-drag h-8 px-3 rounded-md bg-accent hover:bg-accent-hover text-white text-xs font-semibold flex items-center gap-1.5 shadow-sm transition-all active:scale-95 shrink-0"
                  data-ip="${device.ip}" data-port="${device.port}">
            <span>Підключити</span>
            <span class="material-symbols-outlined text-[15px]">arrow_forward</span>
          </button>
        </div>
      `;
    }).join('');

    // Обробники кнопок "Підключити"
    container.querySelectorAll('.connect-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const button = e.currentTarget;
        connectTo(button.dataset.ip, parseInt(button.dataset.port, 10));
      });
    });

    // Обробники кнопок "Знайти порти" (живий хост без відомого порту:
    // шлемо порт 0 — бекенд підбере сам прощупом і перебором)
    container.querySelectorAll('.probe-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const button = e.currentTarget;
        const ip = button.dataset.ip;
        connectTo(ip, 0, `Шукаю порти на ${ip}... (до ~20с)`);
      });
    });

    // Обробники кнопок розгортання панелі парування
    container.querySelectorAll('.toggle-pair-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const index = parseInt(e.currentTarget.dataset.index, 10);
        if (openPairDrawers.has(index)) {
          openPairDrawers.delete(index);
        } else {
          openPairDrawers.add(index);
        }
        renderDeviceList();
      });
    });

    // Обробники кнопок "Спарувати"
    container.querySelectorAll('.submit-pair-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        const button = e.currentTarget;
        const index = button.dataset.index;
        const ip = button.dataset.ip;
        const port = parseInt(button.dataset.port, 10);
        const input = container.querySelector(`.pair-code-input[data-index="${index}"]`);
        const code = input ? input.value.trim() : '';

        if (!code || code.length < 6) {
          showToast('Введіть 6-значний код з екрану', true);
          return;
        }

        pairWith(ip, port, code);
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
      if (data && data.done && bar) {
        bar.classList.remove('animate-scan-line');
      }
    });

    api.onStatus((text) => {
      const statusEl = document.getElementById('scan-status-text');
      const footerStatus = document.getElementById('footer-status');
      if (statusEl) statusEl.textContent = text;
      if (footerStatus) footerStatus.textContent = text;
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
        if (!info) return;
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
  document.getElementById('toggle-unsigned-btn')?.addEventListener('click', () => {
    showUnsigned = !showUnsigned;
    renderDeviceList();
  });

  // Кнопка оновлення сканування
  document.getElementById('rescan-btn')?.addEventListener('click', () => {
    const icon = document.getElementById('rescan-icon');
    const bar = document.getElementById('scan-progress-bar');
    const status = document.getElementById('scan-status-text');

    if (icon) icon.classList.add('rotate-180');
    if (bar) bar.classList.add('animate-scan-line');
    if (status) status.textContent = 'Оновлення списку пристроїв...';

    devices = [];
    openPairDrawers.clear();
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

  // Кнопка розгортання ручного вводу
  document.getElementById('btn-toggle-manual')?.addEventListener('click', () => {
    const drawer = document.getElementById('manual-drawer');
    const chevron = document.getElementById('manual-chevron');
    if (!drawer || !chevron) return;

    const isOpen = drawer.style.maxHeight && drawer.style.maxHeight !== '0px';
    if (isOpen) {
      drawer.style.maxHeight = '0px';
      drawer.classList.add('border-transparent');
      drawer.classList.remove('border-bordercol-subtle');
      chevron.classList.remove('rotate-180');
    } else {
      drawer.style.maxHeight = drawer.scrollHeight + 'px';
      drawer.classList.remove('border-transparent');
      drawer.classList.add('border-bordercol-subtle');
      chevron.classList.add('rotate-180');
    }
  });

  // Підключення вручну
  document.getElementById('manual-connect-btn')?.addEventListener('click', () => {
    const ip = document.getElementById('manual-ip')?.value.trim();
    const portStr = document.getElementById('manual-port')?.value.trim() || '5555';
    const code = document.getElementById('manual-code')?.value.trim();
    const port = parseInt(portStr, 10);

    if (!ip) {
      showToast('Вкажіть IP-адресу', true);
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
