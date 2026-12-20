const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('electronAPI', {
  // Команди від UI до Python
  scanDevices: () => ipcRenderer.invoke('scan-devices'),
  connectDevice: (ip, port, quality) => ipcRenderer.invoke('connect-device', { ip, port, quality }),
  pairDevice: (ip, port, code, quality) => ipcRenderer.invoke('pair-device', { ip, port, code, quality }),
  forgetDevice: (ip) => ipcRenderer.invoke('forget-device', { ip }),
  unlockDevice: (ip, pin, kind) => ipcRenderer.invoke('unlock-device', { ip, pin, kind }),
  forgetPin: (ip) => ipcRenderer.invoke('forget-pin', { ip }),
  calibrateGrid: (ip) => ipcRenderer.invoke('calibrate-grid', { ip }),
  testGrid: (ip) => ipcRenderer.invoke('test-grid', { ip }),
  forgetGrid: (ip) => ipcRenderer.invoke('forget-grid', { ip }),
  requestHistory: () => ipcRenderer.invoke('request-history'),
  checkUpdate: () => ipcRenderer.invoke('check-update'),
  installUpdate: () => ipcRenderer.invoke('install-update'),
  openReleasePage: (url) => ipcRenderer.invoke('open-release-page', { url }),
  updatePhoneApp: (ip) => ipcRenderer.invoke('update-phone-app', { ip }),
  relayList: () => ipcRenderer.invoke('relay-list'),
  relayAdd: (address, key) => ipcRenderer.invoke('relay-add', { address, key }),
  relayRemove: (address) => ipcRenderer.invoke('relay-remove', { address }),

  // Події від Python до UI
  onDeviceFound: (callback) => ipcRenderer.on('device-found', (_, device) => callback(device)),
  onDeviceList: (callback) => ipcRenderer.on('device-list', (_, list) => callback(list)),
  onScanProgress: (callback) => ipcRenderer.on('scan-progress', (_, data) => callback(data)),
  onStatus: (callback) => ipcRenderer.on('status-update', (_, text) => callback(text)),
  onConnectResult: (callback) => ipcRenderer.on('connect-result', (_, result) => callback(result)),
  onPairResult: (callback) => ipcRenderer.on('pair-result', (_, result) => callback(result)),
  onError: (callback) => ipcRenderer.on('error', (_, err) => callback(err)),
  onHistory: (callback) => ipcRenderer.on('history', (_, list) => callback(list)),
  onSession: (callback) => ipcRenderer.on('session', (_, info) => callback(info)),
  onUnlockResult: (callback) => ipcRenderer.on('unlock-result', (_, result) => callback(result)),
  onCalibrateResult: (callback) => ipcRenderer.on('calibrate-result', (_, result) => callback(result)),
  onGridTestResult: (callback) => ipcRenderer.on('grid-test-result', (_, result) => callback(result)),
  onUpdateInfo: (callback) => ipcRenderer.on('update-info', (_, info) => callback(info)),
  onUpdateProgress: (callback) => ipcRenderer.on('update-progress', (_, p) => callback(p)),
  onUpdateResult: (callback) => ipcRenderer.on('update-result', (_, result) => callback(result)),
  onPhoneAppInfo: (callback) => ipcRenderer.on('phone-app-info', (_, info) => callback(info)),
  onPhoneAppProgress: (callback) => ipcRenderer.on('phone-app-progress', (_, p) => callback(p)),
  onPhoneAppResult: (callback) => ipcRenderer.on('phone-app-result', (_, result) => callback(result)),
  onRelays: (callback) => ipcRenderer.on('relays', (_, list) => callback(list)),
  onRelayError: (callback) => ipcRenderer.on('relays-error', (_, text) => callback(text)),

  // Window controls
  minimizeWindow: () => ipcRenderer.send('minimize-window'),
  maximizeWindow: () => ipcRenderer.send('maximize-window'),
  closeWindow: () => ipcRenderer.send('close-window')
});
