const { app, BrowserWindow, dialog, ipcMain, shell } = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { randomUUID } = require('node:crypto');
const { fastbootDriverStatus } = require('./fastboot-driver');
const { removeFastboot, windowsExecutor } = require('../attach_profile/driver-maintenance');

let mainWindow;
let workerBusy = false;
let activeStability = null;
let smokeSameCameraRequests = 0;
const APP_VERSION = app.getVersion();

function userRoot() {
  if (!process.env.LOCALAPPDATA) throw new Error('LOCALAPPDATA is unavailable');
  return path.join(process.env.LOCALAPPDATA, 'Camera Recovery');
}

function log(message) {
  try {
    const root = userRoot();
    fs.mkdirSync(root, { recursive: true });
    fs.appendFileSync(path.join(root, 'native-session.log'),
      `${new Date().toISOString()}  [v${APP_VERSION}] ${String(message).replace(/[\r\n]+/g, ' ')}\n`);
  } catch (error) {
    process.stderr.write(`Session log unavailable: ${error.message}\n`);
  }
}

function workerCommand() {
  if (process.env.CAMERA_RECOVERY_SMOKE === '1' && process.platform !== 'win32') {
    return { executable: process.env.CAMERA_RECOVERY_TEST_PYTHON || '/usr/bin/python3',
      args: [path.resolve(__dirname, '../tests/fake_worker.py')] };
  }
  if (process.platform !== 'win32') {
    throw new Error('Windows worker actions require Windows; this host is for source review only');
  }
  if (!app.isPackaged && process.env.CAMERA_RECOVERY_PYTHON) {
    return { executable: process.env.CAMERA_RECOVERY_PYTHON,
      args: [path.resolve(__dirname, '../worker_entry.py')] };
  }
  const override = process.env.CAMERA_RECOVERY_WORKER;
  if (override) return { executable: override, args: [] };
  const bundled = path.join(process.resourcesPath, 'worker', 'CameraRecoveryWorker.exe');
  const development = path.resolve(__dirname, '../../build/windows-worker-dist/CameraRecoveryWorker/CameraRecoveryWorker.exe');
  const executable = fs.existsSync(bundled) ? bundled : development;
  if (!fs.existsSync(executable)) {
    for (const root of [path.dirname(bundled), path.dirname(development)]) {
      const python = path.join(root, 'python.exe');
      const entry = path.join(root, 'worker_entry.py');
      if (fs.existsSync(python) && fs.existsSync(entry)) return { executable: python, args: [entry] };
    }
    throw new Error('Windows Python worker is not packaged');
  }
  return { executable, args: [] };
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1120, height: 760, minWidth: 900, minHeight: 620,
    backgroundColor: '#f5f7fb', show: process.env.CAMERA_RECOVERY_SMOKE !== '1',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true, nodeIntegration: false, sandbox: true
    }
  });
  mainWindow.setMenuBarVisibility(false);
  mainWindow.loadFile(path.join(__dirname, 'index.html'));
  if (process.env.CAMERA_RECOVERY_SMOKE === '1') mainWindow.webContents.once('did-finish-load', async () => {
    try {
      const result = await mainWindow.webContents.executeJavaScript(`(async () => {
        await sdModelsReady;
        document.getElementById('selectEnglish').click();
        document.getElementById('initialModel').value = 'ILCE-7M4';
        document.getElementById('confirmModel').click();
        document.getElementById('checkBoard').click();
        for (let i = 0; i < 100; i++) {
          if (document.getElementById('boardResult').textContent.includes('ALREADY_INSTALLED')) break;
          await new Promise(resolve => setTimeout(resolve, 50));
        }
        if (document.getElementById('appVersion').textContent !== ${JSON.stringify(APP_VERSION)}) throw new Error('Header release version does not match the installed app');
        document.getElementById('languageButton').click();
        document.getElementById('selectChinese').click();
        const chineseResult = document.getElementById('boardResult').textContent;
        const bootEnglish = 'Disconnect USB, hold BOOT while reconnecting, then release BOOT and check again';
        const bootResult = {status:'NEEDS_USER_ACTION', summary:'RP2040 runtime port did not answer known bridge PING',
                            next_action:bootEnglish};
        const bootMessage = taskText(bootResult);
        setText('boardResult', bootMessage);
        if (!document.getElementById('boardResult').textContent.includes('按住 RP2040 上的 BOOT 键') ||
            document.getElementById('boardResult').textContent.includes(bootEnglish) ||
            !window.localization.translate('Review the saved native NOR receipt before another camera operation').includes('恢复日志'))
          throw new Error('Chinese worker instructions were not localized');
        document.getElementById('languageButton').click();
        document.getElementById('selectEnglish').click();
        if (!document.getElementById('boardResult').textContent.includes(bootEnglish))
          throw new Error('English worker instructions did not return on language switch');
        state.boardJob = 'fixture-board-needs-boot';
        await checkBoard();
        const bootSteps = document.getElementById('bootSteps');
        const bootStyle = getComputedStyle(bootSteps);
        if (bootSteps.hidden || Number(bootStyle.fontWeight) < 700 ||
            bootStyle.color !== 'rgb(185, 28, 28)' ||
            !bootSteps.textContent.includes('release BOOT'))
          throw new Error('BOOTSEL instructions must be visible, bold red, and include releasing BOOT');
        state.boardJob = 'fixture-board-boot-ready';
        await checkBoard();
        if (!bootSteps.hidden) throw new Error('BOOTSEL instructions still shown after entering BOOTSEL');
        state.boardReadyToInstall = false;
        state.boardJob = null;
        setText('boardResult', taskText({status:'ALREADY_INSTALLED', summary:'Fake adapter checked'}));
        if (!taskText({status:'PARTIAL',success_with_skips:true,skipped_regions:[{name:'cp-nor'}]}).includes('cp-nor')) throw new Error('Partial skipped regions missing');
        if (!taskText({status:'VERIFIED',success_with_skips:true}).includes('详情缺失')) throw new Error('Missing skip details warning missing');
        if (taskText({status:'INCOMPLETE',success_with_skips:true,skipped_regions:[{name:'cp-nor'}]}).includes('跳过区域')) throw new Error('Incomplete result incorrectly shown as skip success');
        const pages = [...document.querySelectorAll('.nav')].map(item => item.dataset.page);
        document.querySelector('[data-page="prepareCamera"]').click();
        document.getElementById('cameraReady').click();
        if (!document.getElementById('connection').classList.contains('active')) throw new Error('Camera tutorial does not continue');
        page('stock');
        const models = document.getElementById('sdModel');
        const tips = document.getElementById('sdUsageTips');
        const downloads = document.getElementById('moreFirmwareDownloads');
        if (tips.open || downloads.hidden || downloads.textContent !== 'More download links 🔗')
          throw new Error('A7 IV downloads or collapsed usage tips missing');
        tips.querySelector('summary').click();
        if (!tips.open || tips.querySelectorAll('li').length !== 3)
          throw new Error('SD usage tips did not expand');
        tips.querySelector('summary').click();
        models.value = 'ILCE-7RM5'; models.dispatchEvent(new Event('change'));
        if (document.getElementById('adapterRecovery').hidden || downloads.hidden ||
            !document.getElementById('stockModelLabel').textContent.includes('ILCE-7RM5') ||
            !document.getElementById('adapterRecoveryTitle').textContent.includes('A7R V'))
          throw new Error('R5 guided recovery or model confirmation missing');
        window.localization.applyLanguage('zh');
        if (!document.getElementById('stockModelLabel').textContent.includes('ILCE-7RM5'))
          throw new Error('R5 confirmation reset when switching language');
        window.localization.applyLanguage('en');
        if (!document.getElementById('stockModelLabel').textContent.includes('ILCE-7RM5'))
          throw new Error('R5 English confirmation reset when switching language');
        document.getElementById('preparedCard').click();
        if (document.getElementById('stockReady').hidden) throw new Error('R5 prepared card route missing');
        state.controlVerified = true;
        document.getElementById('stockModel').checked = true;
        document.getElementById('stockPower').checked = true;
        await startStock();
        if (!state.stockJob || !document.getElementById('logText').textContent.includes('Fake R5 stock task prepared'))
          throw new Error('R5 stock task did not receive the selected model');
        document.getElementById('sdBack').click();
        models.value = 'ILME-FX6'; models.dispatchEvent(new Event('change'));
        if (!downloads.hidden || document.getElementById('adapterRecovery').hidden)
          throw new Error('FX6 guided recovery or firmware archive capability mismatch');
        document.getElementById('officialReady').click();
        if (!document.getElementById('officialText').textContent.includes('slot B')) throw new Error('FX6 card instructions missing');
        for (const [id, metadata] of guidedSDModels) {
          if (id === 'ILCE-7M3') continue;
          models.value = id; models.dispatchEvent(new Event('change'));
          if (document.getElementById('adapterRecovery').hidden || connectionCameraModel() !== id ||
              !document.getElementById('stockModelLabel').textContent.includes(id)) throw new Error('Guided model presentation mismatch: ' + id);
          if (!metadata.hardware_tested && !document.getElementById('adapterRecoveryDescription').textContent.includes('pending hardware testing'))
            throw new Error('New model incorrectly presented as hardware tested: ' + id);
          document.getElementById('preparedCard').click();
          state.controlVerified = true;
          document.getElementById('stockModel').checked = true;
          document.getElementById('stockPower').checked = true;
          await checkConnection();
          if (!state.controlVerified) throw new Error('Guided connection failed: ' + id);
          await run({action: 'prepare_card_connection', route: 'camera', camera_model: connectionCameraModel()}, 'sdResult');
          await startStock();
          if (!document.getElementById('logText').textContent.includes('Fake guided stock run ' + id)) throw new Error('Guided stock run lost selected model: ' + id);
          if (!state.stockJob) throw new Error('Guided stock preparation failed: ' + id);
        }
        if (guidedSDModels.size < 7) throw new Error('Registry guided model count mismatch');
        models.value = 'ILCE-7M3'; models.dispatchEvent(new Event('change'));
        if (document.getElementById('usbRecovery').hidden || !document.getElementById('sdEntry').hidden || connectionCameraModel() !== 'ILCE-7M3')
          throw new Error('M3 must use its USB recovery workflow');
        if (state.controlVerified) throw new Error('Changing model retained a verified connection');
        state.controlVerified = true; state.usbFirmware = 'original-m3.DAT';
        document.getElementById('usbModelConfirmed').checked = true;
        document.getElementById('usbPower').checked = true;
        await startStock();
        if (!state.stockJob || !document.getElementById('logText').textContent.includes('Fake M3 USB task prepared'))
          throw new Error('M3 USB task not prepared');
        models.value = 'ILCE-7M4'; models.dispatchEvent(new Event('change'));
        document.getElementById('preparedCard').click();
        if (document.getElementById('stockReady').hidden || !document.getElementById('stockCard').checked) throw new Error('Prepared card route failed');
        document.getElementById('sdBack').click();
        if (state.sdStep !== 'entry' || document.getElementById('sdEntry').hidden) throw new Error('Prepared card back route failed');
        document.getElementById('helpCard').click();
        if (state.sdStep !== 'source' || !document.getElementById('sdEntry').hidden || !document.getElementById('chooseCard').disabled) throw new Error('SD source step mismatch');
        state.dat = 'BODYDATA.DAT'; state.card = 'E:/'; setSDStep('target');
        if (!document.getElementById('sdSource').hidden || document.getElementById('sdTarget').hidden) throw new Error('SD target step mismatch');
        setSDStep('slot'); document.getElementById('confirmSlot').click();
        if (state.sdStep !== 'ready') throw new Error('SD slot confirmation failed');
        document.getElementById('sdBack').click();
        if (state.sdStep !== 'slot') throw new Error('Helper ready back route failed');
        document.getElementById('sdBack').click();
        if (state.sdStep !== 'target') throw new Error('Slot back route failed');
        showStockOutcome('current'); state.stockStarted = Date.now() - 4000; updateTimers();
        if (!document.getElementById('stockChecks').hidden || !document.getElementById('sdBack').hidden || document.getElementById('stockWaitInstructions').hidden || !document.getElementById('stockTimer').textContent.includes('00:00:04')) throw new Error('Stock wait screen mismatch');
        state.waitingStock = false; state.stockStarted = null; document.getElementById('stockOutcome').hidden = true; document.getElementById('stockChecks').hidden = false; setText('stockTimer',''); setSDStep('entry');
        page('restore'); state.controlVerified = true;
        state.restoreTarget = state.taskRoot + '/snapshot';
        document.getElementById('restorePower').checked = true;
        state.restoreStarted = Date.now();
        const restoreVisible = id => !document.getElementById(id).hidden;
        handleProgress({stage:'restore_reconnect', retry:1, max_retries:3});
        if (!restoreVisible('restoreStage') || restoreVisible('restoreVerify') || restoreVisible('restoreWrite'))
          throw new Error('Restore reconnect spinner missing');
        handleProgress({stage:'restore_local_verify', bytes_done:512, bytes_total:2048});
        if (!restoreVisible('restoreVerify') || restoreVisible('restoreStage') ||
            document.getElementById('restoreVerifyBar').value !== .25 ||
            !document.getElementById('restoreBytes').textContent.includes('512 / 2,048 bytes'))
          throw new Error('Restore byte progress missing');
        handleProgress({stage:'fragment_write_verified', completed_fragments:4, planned_fragments:12,
                        verified_fragments:3, failed_fragments:1, fraction:1/3});
        if (!restoreVisible('restoreWrite') || restoreVisible('restoreVerify') ||
            !document.getElementById('restoreFragments').textContent.includes('Processed 4/12'))
          throw new Error('Restore fragment progress missing');
        handleProgress({stage:'restore_nor_wait', elapsed_seconds:3});
        if (!state.norStarted || !restoreVisible('restoreStage') || restoreVisible('restoreWrite') ||
            !document.getElementById('norTimer').textContent.includes('Startup data'))
          throw new Error('NOR stage did not replace fragment progress');
        await startRestore(); const firstRestore = state.restoreJob;
        if (!state.restoreFailure || !document.getElementById('startRestore').textContent.includes('Start fresh')) throw new Error('Failed restore restart missing');
        await startRestore();
        if (firstRestore === state.restoreJob) throw new Error('Restore reused failed job');
        state.restoreTarget = state.taskRoot + '/fixture-restore-success/snapshot';
        await startRestore();
        if (state.restoreFailure || state.verified !== 12 ||
            !document.getElementById('restoreResult').textContent.includes('startup data rebuild verified'))
          throw new Error('Full restore did not show the verified eMMC and NOR outcome');
        state.backupStarted = Date.now() - 2000000; state.backupFinished = null; state.backupVerified = false;
        updateTimers();
        if (document.getElementById('backupProgress').value !== .95) throw new Error('Backup progress must cap at 95%');
        state.backupVerified = true; updateTimers();
        if (document.getElementById('backupProgress').value !== 1) throw new Error('Verified backup must reach 100%');
        state.backupStarted = null;
        document.querySelector('[data-page="backup"]').click();
        const get = id => document.getElementById(id);
        const waitFor = async (predicate, message) => {
          for (let i = 0; i < 160; i++) {
            if (predicate()) return;
            await new Promise(resolve => setTimeout(resolve, 35));
          }
          throw new Error(message);
        };
        const selectBackupFixture = name => {
          state.backupParent = state.taskRoot;
          state.backupJob = state.taskRoot + '/fixture-backup-' + name;
          state.backupRecovery = null;
          updateBackupRecovery();
          get('backupPower').checked = get('backupSpace').checked = true;
          setText('backupResult', '');
        };
        selectBackupFixture('same-anchor');
        get('startBackup').click();
        await waitFor(() => state.backupVerified && !state.backupJob, 'Matching backup did not finish normally');
        if (!get('backupRecovery').hidden) throw new Error('Matching anchors showed a recapture');

        selectBackupFixture('changed-anchor');
        get('startBackup').click();
        await waitFor(() => state.backupVerified && !state.backupJob,
                      'Continued backup did not finish');
        if (!get('backupRecovery').hidden)
          throw new Error('Continued backup opened the regional recapture UI');
        page('connection');
        const remove = document.getElementById('removeFastbootWinUsb');
        if (remove.textContent !== 'Uninstall USB driver' ||
            document.getElementById('fastbootDriver').hidden !== true)
          throw new Error('Optional WinUSB removal must be separate from setup');
        remove.click();
        await waitFor(() => document.getElementById('fastbootRemovalResult').textContent.includes('Disconnect the camera DATA USB'),
                      'Driver removal did not report the read-only inspection result');
        if (!document.getElementById('startStability') || !document.getElementById('checkConnection') ||
            !document.getElementById('removeFastbootWinUsb')) throw new Error('Stability UI removed existing controls');
        const stable = window.connectionStability.start();
        await waitFor(() => state.busy && !document.getElementById('stopStability').disabled,
                      'Stability test did not reserve the worker or enable Stop');
        if (!document.getElementById('checkConnection').disabled) throw new Error('Other operation enabled during stability test');
        let excluded = false;
        try { await window.camera.run({action:'connection_probe'}); }
        catch (error) { excluded = error.message.includes('Another camera task'); }
        if (!excluded) throw new Error('Stability worker did not exclude concurrent camera actions');
        await stable;
        if (!document.getElementById('stabilityResult').classList.contains('stability-success') ||
            !document.getElementById('stabilityTimer').textContent.includes('05:00') ||
            !document.getElementById('stabilityCounts').textContent.includes('Expected Fastboot rebuilds: 1'))
          throw new Error('Expected Fastboot rebuild did not finish as a successful stability check');
        const cancelStable = window.connectionStability.start();
        await waitFor(() => /Checks: [1-9]/.test(document.getElementById('stabilityCounts').textContent),
                      'Cancellation fixture did not emit a sample');
        document.getElementById('stopStability').click();
        await cancelStable;
        if (!document.getElementById('stabilityResult').classList.contains('stability-warning') ||
            document.getElementById('stabilityResult').classList.contains('stability-success') ||
            !document.getElementById('stopStability').hidden)
          throw new Error('Stopped stability test was presented as passed');
        window.localization.applyLanguage('zh');
        if (!document.getElementById('startStability').textContent.includes('检查连接稳定性') ||
            !document.getElementById('stabilityResult').textContent.includes('未完成稳定性验证'))
          throw new Error('Chinese stability UI did not localize');
        window.localization.applyLanguage('en');
        state.backupStarted = null;
        page('board');
        return { pages, modelCount: models.options.length, freshRestore: firstRestore !== state.restoreJob, title: document.getElementById('pageTitle').textContent,
          result: document.getElementById('boardResult').textContent,
          chineseResult,
          language: document.documentElement.lang,
          log: document.getElementById('logText').textContent,
          untranslated: (document.querySelector('.shell').textContent.match(/[\u3400-\u9fff]+/g) || []) };
      })()`);
      if (result.pages.length !== 6 || result.modelCount !== 25 || !result.freshRestore || result.language !== 'en' || !result.title.includes('Multi adapter') ||
          !result.result.includes('ALREADY_INSTALLED') ||
          !result.chineseResult.includes('转接头已安装') || !result.log.includes('reconcile') ||
          result.untranslated.length)
        throw new Error(`Electron smoke failed: ${JSON.stringify(result)}`);
      process.stdout.write(`ELECTRON_UI_SMOKE_OK ${JSON.stringify(result)}\n`);
      app.exit(0);
    } catch (error) {
      process.stderr.write(`ELECTRON_UI_SMOKE_FAILED ${error.stack || error}\n`);
      app.exit(1);
    }
  });
}

app.whenReady().then(() => {
  createWindow();
  app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
});
app.on('before-quit', () => {
  if (activeStability) {
    try { fs.writeFileSync(activeStability.stopFile, 'stop\n', { encoding: 'utf8', mode: 0o600 }); }
    catch (error) { log(`Connection stability close signal: ${error.message}`); }
  }
});
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });

ipcMain.handle('open-firmware-archive', (_event, model) => {
  const urls = {
    'ILCE-7M4': 'https://bluepotato.shop/a74images.html',
    'ILCE-7RM5': 'https://bluepotato.shop/a7r5images.html'
  };
  if (!Object.hasOwn(urls, model)) throw new Error('No firmware archive for this camera model');
  return shell.openExternal(urls[model]);
});

ipcMain.handle('open-support', (_event, model) => {
  const models = ['ILCE-7M4','ILCE-7M3','ILCE-7RM5','ILCE-7RM4A','ILCE-7RM3','ILCE-7RM4','ILCE-7RM3A','ILCE-7SM3','ILCE-6600','ILCE-6400A','ILCE-6400','ILCE-6100A','ILCE-6100','ILCE-9M3','ILCE-9M2','ILCE-9','ILCE-1M2','ILCE-1','ILME-FX6','ILME-FX3A','ILME-FX3','ILME-FX30','ILME-FX2','ZV-1A','ZV-1'];
  if (!models.includes(model)) throw new Error('Unsupported camera model');
  const product = model === 'ILME-FX6' ? 'ilme-fx6v' : model.toLowerCase();
  return shell.openExternal(`https://www.sony.com/electronics/support/product/${product}/downloads`);
});

ipcMain.handle('fastboot-driver-status', async () => {
  if (process.platform !== 'win32') return 'unknown';
  try {
    const result = await fastbootDriverStatus();
    log(`Fastboot Windows PnP: ${result}${result === 'driver_missing' ? ' (Code 28)' : ''}`);
    return result;
  } catch (error) {
    log(`Fastboot Windows PnP query failed: ${error.message}`);
    return 'unknown';
  }
});

ipcMain.handle('open-fastboot-driver', async () => {
  if (process.platform !== 'win32' || workerBusy) throw new Error('Driver setup is not available now');
  workerBusy = true;
  try {
    if (await fastbootDriverStatus() !== 'driver_missing') throw new Error('A single Fastboot device with Code 28 is required');
    const directory = path.join(process.resourcesPath, 'fastboot-driver');
    const preset = path.join(directory, 'A7M4-Fastboot.cfg');
    const installer = path.join(directory, 'zadig.exe');
    if (!fs.existsSync(preset) || !fs.existsSync(installer)) throw new Error('Offline WinUSB files are missing');
    shell.showItemInFolder(preset);
    const error = await shell.openPath(installer);
    if (error) throw new Error(error);
  } finally {
    workerBusy = false;
  }
});

ipcMain.handle('remove-fastboot-winusb', async (_event, language) => {
  const smoke = !app.isPackaged && process.env.CAMERA_RECOVERY_SMOKE === '1' && process.platform !== 'win32';
  if (workerBusy || (!smoke && process.platform !== 'win32'))
    throw new Error('Driver removal is not available now');
  workerBusy = true;
  try {
    return await removeFastboot({
      driver: smoke ? { inspect: async () => ({ code: 'present' }) } : windowsExecutor(),
      showDialog: options => dialog.showMessageBox(mainWindow, options),
      language,
      log
    });
  } finally {
    workerBusy = false;
  }
});

ipcMain.handle('paths', () => ({ taskRoot: path.join(userRoot(), 'Tasks'), platform: process.platform, version: APP_VERSION }));

ipcMain.handle('choose', async (_event, kind) => {
  const properties = ['dat', 'firmware', 'boot0'].includes(kind) ? ['openFile'] : ['openDirectory'];
  const options = { properties, filters: kind === 'dat' ? [{ name: 'DAT', extensions: ['dat'] }] : kind === 'firmware' ? [{ name: 'Original firmware', extensions: ['dat', 'exe', 'dmg'] }] : kind === 'boot0' ? [{ name: 'boot0 backup', extensions: ['bin'] }] : undefined };
  const selection = await dialog.showOpenDialog(mainWindow, options);
  return selection.canceled ? null : selection.filePaths[0];
});

ipcMain.handle('backup-destination', (_event, selected) => {
  if (typeof selected !== 'string') throw new Error('Choose a backup save location');
  const receipt = path.join(selected, 'task.json');
  if (fs.existsSync(receipt)) {
    const task = JSON.parse(fs.readFileSync(receipt, 'utf8'));
    if (task.kind !== 'full_backup') throw new Error('Choose a save location or an existing full backup task folder');
    return { parent: path.dirname(selected), job: selected };
  }
  if (path.basename(selected).startsWith('full_backup-')) throw new Error('The backup folder has no valid task record');
  return { parent: selected, job: null };
});

ipcMain.handle('resolve-snapshot', (_event, selected) => {
  if (typeof selected !== 'string') throw new Error('Choose a backup folder');
  const task = path.join(selected, 'task.json');
  if (path.basename(selected).startsWith('scoped_restore-') ||
      (fs.existsSync(task) && JSON.parse(fs.readFileSync(task, 'utf8')).kind === 'scoped_restore'))
    throw new Error('Old restore tasks cannot resume. Choose a verified snapshot or backup folder to create a fresh restore task.');
  const direct = path.join(selected, 'verified.json');
  const nested = path.join(selected, 'snapshot', 'verified.json');
  if (fs.existsSync(direct) && fs.existsSync(nested))
    throw new Error('Both selected folder and its snapshot child contain verified.json; choose the snapshot folder explicitly');
  if (fs.existsSync(direct)) return selected;
  if (fs.existsSync(nested)) return path.join(selected, 'snapshot');
  throw new Error('Selected folder has no verified snapshot receipt');
});

ipcMain.handle('read-logs', () => {
  const file = path.join(userRoot(), 'native-session.log');
  if (!fs.existsSync(file)) return '';
  const raw = fs.readFileSync(file, 'utf8');
  return raw;
});

ipcMain.handle('confirm', async (_event, title, detail, language) => {
  if (!app.isPackaged && process.platform !== 'win32' && process.env.CAMERA_RECOVERY_SMOKE === '1') {
    return title !== 'Confirm the same physical camera' || ++smokeSameCameraRequests > 1;
  }
  const response = await dialog.showMessageBox(mainWindow, {
    type: 'warning', buttons: language === 'en' ? ['Cancel', 'Continue'] : ['取消', '继续'],
    defaultId: 0, cancelId: 0,
    title: String(title), message: String(detail), noLink: true
  });
  return response.response === 1;
});

ipcMain.handle('stop-stability', async () => {
  if (!activeStability) return { requested: false };
  // Signal the runner; do not terminate a bridge upload midway.
  fs.writeFileSync(activeStability.stopFile, 'stop\n', { encoding: 'utf8', mode: 0o600 });
  log('connection_stability: Stop requested; waiting for the current probe or RAM entry to finish');
  return { requested: true };
});

ipcMain.handle('worker', async (event, request) => {
  if (!request || typeof request !== 'object' || typeof request.action !== 'string') {
    throw new Error('Invalid worker action');
  }
  const metadataOnly = request.action === 'sd_models';
  if (workerBusy && !metadataOnly) throw new Error('Another camera task is still running');
  const { executable, args } = workerCommand();
  if (!metadataOnly) workerBusy = true;
  try {
    if (request.action === 'connection_stability') {
      const folder = path.join(userRoot(), 'StabilityChecks');
      fs.mkdirSync(folder, { recursive: true });
      const id = randomUUID().replace(/-/g, '');
      activeStability = { stopFile: path.join(folder, `${id}.stop`) };
      request = { ...request, stop_file: activeStability.stopFile };
    }
    log(`Started ${request.action}`);
    return await new Promise((resolve, reject) => {
      const child = spawn(executable, args, {
        windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
        env: { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }
      });
      let lineBuffer = '';
      let stderr = '';
      let finalResult;
      let finalError;
      child.stdout.setEncoding('utf8');
      child.stdout.on('data', chunk => {
        lineBuffer += chunk;
        for (;;) {
          const newline = lineBuffer.indexOf('\n');
          if (newline < 0) break;
          const line = lineBuffer.slice(0, newline);
          lineBuffer = lineBuffer.slice(newline + 1);
          let message;
          try { message = JSON.parse(line); } catch { continue; }
          if (message.type === 'progress') {
            if (!event.sender.isDestroyed()) event.sender.send('worker-progress', message.event);
            log(`${message.event?.stage || 'progress'}: ${message.event?.message || ''}`);
            if (message.event?.stage?.startsWith('windows_') || message.event?.stage === 'connection_stability') {
              log(`${message.event?.stage === 'connection_stability' ? 'Connection stability diagnostics' : 'Windows I/O diagnostics'}: ${JSON.stringify(message.event)}`);
            }
          } else if (message.type === 'result') finalResult = message.result;
          else if (message.type === 'error') finalError = message;
        }
      });
      child.stderr.setEncoding('utf8');
      child.stderr.on('data', chunk => { stderr = (stderr + chunk).slice(-8192); });
      child.on('error', reject);
      child.on('close', code => {
        if (finalError) {
          log(`Worker failed: ${finalError.error || 'unknown error'}; diagnostics=${JSON.stringify({
            action: request.action, error_type: finalError.error_type,
            errno: finalError.errno, winerror: finalError.winerror,
            filename: finalError.filename, filename2: finalError.filename2,
            output_dir: request.output_dir, job_dir: request.job_dir
          })}`);
          reject(Object.assign(new Error(finalError.error || 'Worker failed'), { detail: finalError }));
        } else if (finalResult) {
          log(`Result: ${finalResult.status || 'unknown'}; ${finalResult.summary || ''}`);
          resolve(finalResult);
        } else reject(new Error(`Worker returned no result (exit ${code}): ${stderr}`));
      });
      child.stdin.end(JSON.stringify(request) + '\n');
    });
  } finally {
    if (request.action === 'connection_stability' && activeStability) {
      try { fs.unlinkSync(activeStability.stopFile); } catch (error) {
        if (error.code !== 'ENOENT') log(`Connection stability stop cleanup: ${error.message}`);
      }
      activeStability = null;
    }
    if (!metadataOnly) workerBusy = false;
  }
});

ipcMain.handle('export-logs', async (_event, taskDirs = []) => {
  const choice = await dialog.showOpenDialog(mainWindow, { properties: ['openDirectory'] });
  if (choice.canceled) return null;
  const output = path.join(choice.filePaths[0], `Camera-Recovery-logs-v${APP_VERSION}-${Date.now()}`);
  fs.mkdirSync(output);
  const ownLog = path.join(userRoot(), 'native-session.log');
  if (fs.existsSync(ownLog)) fs.copyFileSync(ownLog, path.join(output, 'native-session.log'));
  const stabilityFolder = path.join(userRoot(), 'StabilityChecks');
  if (fs.existsSync(stabilityFolder)) {
    const reports = fs.readdirSync(stabilityFolder).filter(name => /^[a-f0-9]{32}\.json$/.test(name))
      .map(name => ({ name, file: path.join(stabilityFolder, name) }))
      .filter(row => fs.lstatSync(row.file).isFile() && fs.statSync(row.file).size <= 2 * 1024 * 1024)
      .sort((a, b) => fs.statSync(b.file).mtimeMs - fs.statSync(a.file).mtimeMs).slice(0, 5);
    if (reports.length) {
      const folder = path.join(output, 'connection-stability'); fs.mkdirSync(folder);
      for (const row of reports) fs.copyFileSync(row.file, path.join(folder, row.name));
    }
  }
  const smallReceipts = ['task.json', 'manifest.json', 'journal.json', 'result.json',
    'capture-receipt.json', 'verified.json', 'stock-composite-plan.json',
    'camera-update-complete.json', 'camera-update-failed.json', 'restore-start.json',
    'stock-authorization.json', 'nor-flow.json', 'nor-admission.json', 'restore-result.json',
    'nor-rebuild/job.json'];
  for (const [index, directory] of taskDirs.slice(-12).entries()) {
    if (typeof directory !== 'string' || !fs.existsSync(directory)) continue;
    const destination = path.join(output, `task-${index + 1}`);
    fs.mkdirSync(destination);
    for (const name of smallReceipts) {
      const source = path.join(directory, name);
      if (fs.existsSync(source) && fs.statSync(source).isFile() && fs.statSync(source).size <= 2 * 1024 * 1024) {
        fs.mkdirSync(path.dirname(path.join(destination, name)), { recursive: true });
        fs.copyFileSync(source, path.join(destination, name));
      }
    }
  }
  return output;
});
