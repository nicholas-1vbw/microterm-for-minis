// SPDX-License-Identifier: Apache-2.0
// Exercise the bundled page's idle policy with a controlled clock and guest.
import vm from 'node:vm';
import assert from 'node:assert/strict';
import { load } from './common.mjs';
const script = load().page.split('<script>')[1].split('</script>')[0];
const timers = new Map(), sent = [];
let next = 0;
const ctx = vm.createContext({ TextEncoder, TextDecoder, console, minis: {},
  BroadcastChannel: class {}, localStorage: { getItem: () => null },
  setTimeout: (f, ms) => { timers.set(++next, {f,ms}); return next; },
  clearTimeout: id => timers.delete(id), sendLine: line => sent.push(line) });
const evaluate = s => vm.runInContext(s, ctx);
evaluate(script);
evaluate('feed = sendLine; ask = () => Promise.resolve("900"); machineMB = 1024; rest(); rest()');
async function tick() {
  assert.equal(timers.size, 1);
  const [t] = timers.values();
  assert.equal(t.ms, 10000);
  timers.clear();
  await t.f();
}
await tick();
assert.deepEqual(sent.splice(0), ['B|131072']);
evaluate('ask = () => Promise.resolve("320"); rest()');
await tick();
assert.deepEqual(sent.splice(0), ['B|32768']);
evaluate('ask = () => Promise.resolve("128"); rest()');
await tick();
assert.deepEqual(sent.splice(0), ['B|0']);
for (const state of ['jobs.set(1,{})','saved = true','stopped = true','machineMB = 512','leaving = true']) {
  evaluate('jobs.clear(); stopped = saved = null; leaving = false; machineMB = 1024; '+state+'; rest()');
  await tick();
  assert.deepEqual(sent, [], state);
}
evaluate('leaving=false; ask = async () => { jobs.set(2,{}); return "900"; }; rest()');
await tick();
assert.deepEqual(sent, []);
console.log('PASS: idle timer, memory bounds, active job, suspend and new job during query');
