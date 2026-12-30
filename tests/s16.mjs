// SPDX-License-Identifier: Apache-2.0
// Test actual worker capability selection, including the desktop UA used by iPhones.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import { resolve } from 'node:path';
const source = fs.readFileSync(process.argv[2] ? resolve(process.argv[2], 'files/tinyarm-jit.js') : new URL('../files/tinyarm-jit.js', import.meta.url), 'utf8');
const SMALL = 1 << 9;
for (const [userAgent, pattern, small, feedback] of [
  ['Macintosh AppleWebKit/605.1.15 Safari/605.1.15', false, true, 2],
  ['Macintosh AppleWebKit/605.1.15 Safari/605.1.15', true, false, 0],
  ['iPhone AppleWebKit/605 Mobile/15', false, true, 2],
  ['iPhone AppleWebKit/605 Mobile/15', true, false, 2],
  ['AppleWebKit/537.36 Chrome/123', false, false, 0],
  ['Firefox/132', false, false, 0],
]) {
  const context = { atob, navigator: { userAgent }, URLPattern: pattern ? class {} : undefined };
  vm.runInNewContext(source, context);
  const host = Object.create(context.TinyArmJitHost.prototype);
  Object.assign(host, { enabled: true, memory: { buffer: new SharedArrayBuffer(16) }, table: {},
    mobileWebKit: userAgent.includes('Mobile/'), compiledCount: 0 });
  assert.equal(Boolean(host.caps() & SMALL), small, userAgent);
  assert.equal(host._costFeedback(), feedback, userAgent);
  host.enabled = false;
  assert.equal(host.caps(), 0);
}
console.log('PASS: JIT capability, cost feedback and disabled JIT on six host profiles');
