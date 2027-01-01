// No Electron process or devices: pin the versioned Windows session-log contract.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const main = fs.readFileSync(path.join(__dirname, '../app/main.js'), 'utf8');
const version = require('../package.json').version;

assert.match(main, /const APP_VERSION = app\.getVersion\(\);/);
assert.ok(main.includes('`${new Date().toISOString()}  [v${APP_VERSION}] ${String(message).replace(/[\\r\\n]+/g, \' \')}\\n`'),
  'every Windows session-log line carries the app version');
assert.ok(main.includes('Camera-Recovery-logs-v${APP_VERSION}-'),
  'exported Windows log folder names carry the app version');
assert.equal(version, '0.5.6');
console.log('Windows log version: session lines and exported folder carry the app version');
