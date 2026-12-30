// SPDX-License-Identifier: Apache-2.0
// The memory the machine lends to the page: how much, when, and never with older files.
//
//   node tests/balloon.mjs [provider.js]
import vm from 'vm';
import { check, finish, load } from './common.mjs';

const { page } = load();
const from = page.indexOf('let machineMB = 0;'), to = page.indexOf('// A file the emulator is made of');
if (from < 0 || to < from) throw new Error('the page has changed');
const code = page.slice(from, to);

function world({ memoryMB, spareMB, jobs = 0 }) {
  const timers = [], fed = [];
  const context = vm.createContext({
    Math, jobs: { size: jobs }, stopped: false, saved: null,
    feed: text => fed.push(text), ask: async () => String(spareMB) + '\n',
    setTimeout: (f, ms) => timers.push({ f, ms }), clearTimeout: n => { if (n) timers[n - 1] = null; },
  });
  vm.runInContext(code + `\nmachineMB = ${memoryMB}; this.api = { lend, rest };`, context);
  return { fed, timers, context, ...context.api, fire: async () => { const t = timers.filter(Boolean).pop(); await t.f(); return t.ms; } };
}
const MB = 256; // pages of 4 KB

let w = world({ memoryMB: 1024, spareMB: 900 });
w.lend(512); check('512 MB are lent in pages of 4 KB', w.fed[0] === 'B|' + 512 * MB, w.fed);
w.lend(-3); check('never less than nothing', w.fed[1] === 'B|0', w.fed);

w = world({ memoryMB: 1024, spareMB: 900 });
w.rest(); w.rest();
check('one wait after the last command', w.timers.filter(Boolean).length === 1);
check('of 10 seconds', await w.fire() === 10000);
check('an idle machine of 1 GB keeps 512 MB', w.fed.join() === 'B|' + 512 * MB, w.fed);

w = world({ memoryMB: 1024, spareMB: 300 });
w.rest(); await w.fire();
check('what a program in the background uses is not lent', w.fed.join() === 'B|' + 108 * MB, w.fed);

w = world({ memoryMB: 1024, spareMB: 100 });
w.rest(); await w.fire();
check('nothing is lent when there is no room', w.fed.join() === 'B|0', w.fed);

w = world({ memoryMB: 512, spareMB: 400 });
w.rest(); await w.fire();
check('a machine of 512 MB keeps all while it runs', !w.fed.length, w.fed);

w = world({ memoryMB: 1024, spareMB: 900, jobs: 1 });
w.rest(); await w.fire();
check('nothing changes while a command runs', !w.fed.length, w.fed);

w = world({ memoryMB: 1024, spareMB: 900 });
w.rest(); w.context.saved = () => {}; await w.fire();
check('nor while the machine is saved', !w.fed.length, w.fed);

check('older emulator files are asked for a balloon first', page.includes('[ -d /sys/bus/virtio/drivers/virtio_balloon ] &&'));
finish();
