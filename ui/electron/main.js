const { app, BrowserWindow, ipcMain, shell } = require('electron');
const path = require('path');
const net = require('net');
const PythonBridge = require('./python-bridge');

// --- Linux fixes: root sandbox + Wayland/GPU ---
// Electron на Linux падає мовчки в 3 типових випадках:
//  1) запуск від root без --no-sandbox ("Running as root without --no-sandbox is not supported");
//  2) Wayland-сесія без ozone-hint (порожнє/чорне вікно);
//  3) битий GPU-стек (VM, старі драйвери) — лікується --disable-gpu.
function isRoot() {
  try {
    return typeof process.getuid === 'function' && process.getuid() === 0;
  } catch (e) {
    return false;
  }
}
if (process.platform === 'linux') {
  if (isRoot() || process.argv.includes('--no-sandbox')) {
    app.commandLine.appendSwitch('no-sandbox');
  }
  // Wayland: нехай Chromium сам вибере бекенд (x11/wayland).
  if (!process.argv.includes('--ozone-platform-hint') && !process.argv.includes('--ozone-platform')) {
    app.commandLine.appendSwitch('ozone-platform-hint', 'auto');
  }
  // Опціонально: ELECTRON_DISABLE_GPU=1 ./START_UI.sh — для VM/старих GPU.
  if (process.env.ELECTRON_DISABLE_GPU === '1' || process.argv.includes('--disable-gpu')) {
    app.disableHardwareAcceleration();
  }
}

let mainWindow;
let bridge = null;
const isParentPython = process.argv.includes('--parent-python');

function getPyPort() {
  const i = process.argv.indexOf('--py-port');
  if (i >= 0 && process.argv[i + 1]) {
    const p = parseInt(process.argv[i + 1], 10);
    if (p > 0 && p < 65536) return p;
  }
  return 0;
}

// Події що прийшли до готовності сторінки — в чергу, інакше webContents.send
// губить їх мовчки (бекенд сканує швидше ніж вантажиться вікно).
let pageReady = false;
let pendingEvents = [];

function deliverToWindow(channel, data) {
  if (pageReady && mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send(channel, data);
    console.log('[EV -> UI]', channel);
  } else {
    pendingEvents.push({ channel, data });
    console.log('[EV queued]', channel, '(сторінка ще не готова)');
  }
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 700,
    height: 600,
    frame: false,
    resizable: false,
    // Інтерфейс розрахований на 700x600: без розгортання (і подвійного кліку по заголовку)
    maximizable: false,
    // Показуємо, коли сторінка вже намальована — без порожнього темного прямокутника
    show: false,
    transparent: false,
    backgroundColor: '#101417',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false
    }
  });

  mainWindow.loadFile(path.join(__dirname, '../renderer/index.html'));
  const showWin = () => { if (mainWindow && !mainWindow.isDestroyed() && !mainWindow.isVisible()) mainWindow.show(); };
  mainWindow.once('ready-to-show', showWin);
  setTimeout(showWin, 3000); // запасний варіант: сторінка не намалювалась — показати все одно

  mainWindow.webContents.on('did-finish-load', () => {
    pageReady = true;
    console.log('[EV flush]', pendingEvents.length, 'подій з черги');
    for (const ev of pendingEvents) {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send(ev.channel, ev.data);
      }
    }
    pendingEvents = [];
  });

  mainWindow.on('closed', () => {
    mainWindow = null;
    pageReady = false;
  });
}

function sendToPython(cmd) {
  if (isParentPython) {
    try {
      process.stdout.write(JSON.stringify(cmd) + '\n');
    } catch (e) {
      console.error('[Parent Python Send Error]', e);
    }
  } else if (bridge) {
    bridge.send(cmd);
  }
}

function setupBackendCommunication() {
  if (isParentPython) {
    // Події бекенд->вікно: основний канал — TCP-сокет (--py-port), бо stdin
    // в Electron на Windows глухий. Команди вікно->бекенд і далі йдуть через
    // stdout (той працює). stdin-слухач лишаємо як запасний.
    const handleBackendLine = (trimmed) => {
      if (!trimmed) return;
      try {
        const event = JSON.parse(trimmed);
        if (event && event.event) {
          console.log('[EV <- backend]', event.event);
          if (event.event === 'close-window') {
            if (mainWindow) mainWindow.close();
            return;
          }
          deliverToWindow(event.event, event.data);
        }
      } catch (e) {
        console.log('[Parent Python Log]', trimmed);
      }
    };

    const pyPort = getPyPort();
    if (pyPort) {
      const sock = net.createConnection({ host: '127.0.0.1', port: pyPort }, () => {
        console.log('[EV] py-socket connected');
      });
      sock.setEncoding('utf8'); // символ UTF-8 може бути розрізаний між шматками
      let sockBuf = '';
      sock.on('data', (chunk) => {
        sockBuf += chunk.toString('utf-8');
        const lines = sockBuf.split('\n');
        sockBuf = lines.pop();
        for (const line of lines) {
          handleBackendLine(line.trim());
        }
      });
      sock.on('error', (e) => {
        console.log('[EV] py-socket error:', e.message);
      });
      sock.on('close', () => {
        console.log('[EV] py-socket closed');
      });
    }

    process.stdin.setEncoding('utf8');
    let buffer = '';
    process.stdin.on('data', (chunk) => {
      buffer += chunk.toString('utf-8');
      const lines = buffer.split('\n');
      buffer = lines.pop();

      for (const line of lines) {
        handleBackendLine(line.trim());
      }
    });
  } else {
    const projectRoot = path.join(__dirname, '../..');
    bridge = new PythonBridge(projectRoot);

    const forwardEvents = [
      'device-found',
      'device-list',
      'scan-progress',
      'status-update',
      'connect-result',
      'pair-result',
      'history',
      'session',
      'unlock-result',
      'calibrate-result',
      'grid-test-result',
      'update-info',
      'update-progress',
      'update-result',
      'phone-app-info',
      'phone-app-progress',
      'phone-app-result',
      'relays',
      'relays-error',
      'error'
    ];

    for (const ev of forwardEvents) {
      bridge.on(ev, (data) => {
        console.log('[EV <- backend]', ev);
        deliverToWindow(ev, data);
      });
    }

    // Бекенд просить закрити вікно (оновлення завантажено: Python виходить, скрипт
    // оновлення відкриє програму знову). Без цього старе вікно лишалось би з мертвим
    // бекендом поруч із новим.
    let quitting = false;
    bridge.on('close-window', () => {
      console.log('[EV <- backend] close-window');
      quitting = true;
      if (mainWindow) mainWindow.close();
    });

    // Бекенд впав — кажемо про це у вікні, а не мовчки «вічний скан»
    app.on('before-quit', () => { quitting = true; });
    bridge.on('exit', (code) => {
      if (quitting || code === 0) return;
      deliverToWindow('error', {
        message: `Python backend stopped (code ${code}). Check that Python 3 is installed; ` +
                 'details: START.bat check / ./START.sh check'
      });
    });
    bridge.on('python-error', (text) => {
      if (/Traceback|Error:/.test(String(text))) {
        deliverToWindow('error', { message: String(text).split('\n').slice(-1)[0] });
      }
    });

    bridge.start();
  }
}

app.whenReady().then(() => {
  createWindow();
  setupBackendCommunication();
});

// IPC handlers для команд від UI
ipcMain.handle('scan-devices', async () => {
  sendToPython({ type: 'scan' });
});

ipcMain.handle('connect-device', async (event, { ip, port, quality }) => {
  sendToPython({ type: 'connect', ip, port, quality: quality || 'auto' });
});

ipcMain.handle('pair-device', async (event, { ip, port, code, quality }) => {
  sendToPython({ type: 'pair', ip, port, code, quality: quality || 'auto' });
});

ipcMain.handle('forget-device', async (event, { ip }) => {
  sendToPython({ type: 'forget', ip });
});

ipcMain.handle('unlock-device', async (event, { ip, pin, kind }) => {
  const kinds = ['pin', 'password', 'pattern', 'swipe'];
  sendToPython({ type: 'unlock', ip, pin: pin || '', kind: kinds.includes(kind) ? kind : '' });
});

ipcMain.handle('calibrate-grid', async (event, { ip }) => {
  sendToPython({ type: 'calibrate', ip });
});

ipcMain.handle('test-grid', async (event, { ip }) => {
  sendToPython({ type: 'test-grid', ip });
});

ipcMain.handle('forget-grid', async (event, { ip }) => {
  sendToPython({ type: 'forget-grid', ip });
});

ipcMain.handle('forget-pin', async (event, { ip }) => {
  sendToPython({ type: 'forget-pin', ip });
});

ipcMain.handle('request-history', async () => {
  sendToPython({ type: 'history' });
});

ipcMain.handle('check-update', async () => {
  sendToPython({ type: 'update-check' });
});

ipcMain.handle('install-update', async () => {
  sendToPython({ type: 'update-install' });
});

ipcMain.handle('update-phone-app', async (event, { ip }) => {
  sendToPython({ type: 'phone-app-update', ip });
});

// Власні relay-сервери для віддаленого режиму (build/tunnel/relays.json)
ipcMain.handle('relay-list', async () => {
  sendToPython({ type: 'relay-list' });
});

ipcMain.handle('relay-add', async (event, { address, key }) => {
  sendToPython({ type: 'relay-add', address: String(address || ''), key: String(key || '') });
});

ipcMain.handle('relay-remove', async (event, { address }) => {
  sendToPython({ type: 'relay-remove', address: String(address || '') });
});

// Сторінка релізу відкривається в браузері — тільки github.com
ipcMain.handle('open-release-page', async (event, { url }) => {
  if (typeof url === 'string' && /^https:\/\/github\.com\//.test(url)) {
    await shell.openExternal(url);
  }
});

// Window controls
ipcMain.on('minimize-window', () => {
  if (mainWindow) mainWindow.minimize();
});

ipcMain.on('maximize-window', () => {
  if (!mainWindow) return;
  if (mainWindow.isMaximized()) {
    mainWindow.unmaximize();
  } else {
    mainWindow.maximize();
  }
});

ipcMain.on('close-window', () => {
  sendToPython({ type: 'close' });
  if (bridge) bridge.stop();
  if (mainWindow) mainWindow.close();
});

app.on('window-all-closed', () => {
  if (bridge) bridge.stop();
  if (process.platform !== 'darwin') {
    app.quit();
  }
});
