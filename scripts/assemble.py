#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Puts what the page of MicroTerm for Minis (unofficial) needs into one folder.

    assemble.py MICROTERM TINYARM OUT          the emulator and its workers
    assemble.py MICROTERM TINYARM OUT WORK     and the kernel, the boot image, files.json

MICROTERM is a copy of the MicroTerm sources, TINYARM one of TinyARM with
emulator.patch, built. WORK has what build.sh made: pack/ and template.gz. The
result is OUT/files. files.json names every file with its SHA-256; provider.js
reads it first.

The workers are those of MicroTerm and TinyARM (Apache-2.0) and browser_wasi_shim
(MIT OR Apache-2.0) with the changes below. Each change names the text that it
replaces, so another revision of these projects fails here instead of giving
files that nobody tried.
"""
import gzip, hashlib, json, shutil, sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

# The first line of each changed file. The date is that of the last change.
NOTICE = "// Modified for the Minis iPhone provider (2026-12-26). Derived from %s. See licenses/NOTICE.md.\n"

# WebKit has no SharedArrayBuffer in name inside workers of an app's own scheme,
# though the page is cross-origin isolated.
SHIM = ("if (typeof SharedArrayBuffer === 'undefined') { try { self.SharedArrayBuffer = "
        "new WebAssembly.Memory({initial: 0, maximum: 0, shared: true}).buffer.constructor; } catch (e) {} }\n")


WORKER = [
    # The pieces come as gzip files: the app passes them on as they are.
    ("const reader = res.body.getReader();",
     "const reader = (url.endsWith('.gz') ? res.body.pipeThrough(new DecompressionStream('gzip')) : res.body).getReader();"),
    # The tag of a saved machine must not depend on how the file was served.
    ("const wasmTag = etag || `${cl}:${lm}` || 'streaming';", "const wasmTag = self.WASM_TAG;"),
    ("const wasmTag = etag || String(buf.byteLength);", "const wasmTag = self.WASM_TAG;"),
]

# A disk access is a trip to the disk's worker and back. A message to wake it goes
# through its event loop, which takes longer than a small access itself. So the
# worker stays for a moment after each access and is woken by the shared state;
# with nothing to do it goes back to messages. WebKit now and then hands over such a
# message only after a second, and further messages do not help: the whole machine
# stood still for that second, in two of three starts. So for some seconds after an
# access the worker also looks at the shared state by itself.
CPU_DISK = [
    ("    this.opPort.postMessage({type: 'op'});\n    while (Atomics.load(this.ctrl, 0) === 1) {",
     "    // 10: the worker is awake. It looks at the state once more after it clears this.\n"
     "    if (Atomics.load(this.ctrl, 10) === 1) Atomics.notify(this.ctrl, 0);\n"
     "    else this.opPort.postMessage({type: 'op'});\n"
     "    for (let i = 0; i < 4000 && Atomics.load(this.ctrl, 0) === 1; i += 1);\n"
     "    while (Atomics.load(this.ctrl, 0) === 1) {"),
]
DISK_WORKER = [
    ("async function handlePendingOp() {", """const CTRL_AWAKE = 10;
const STAY_MS = 2; // after the last access
const TURN_MS = 50; // then other messages and timers have their turn
const LOOK_MS = 10; // how often it looks by itself
const LOOK_FOR_MS = 5000; // after the last access
let usedAt = 0;
let looking = null;

function keepLooking() {
  usedAt = performance.now();
  looking ??= setInterval(() => {
    if (Atomics.load(ctrl, CTRL_STATE) === 1) {
      opChain = opChain.then(() => servePendingOps());
    } else if (performance.now() - usedAt > LOOK_FOR_MS) {
      clearInterval(looking);
      looking = null;
    }
  }, LOOK_MS);
}

async function servePendingOps() {
  if (!ctrl || !payload || !diskDir || Atomics.load(ctrl, CTRL_STATE) !== 1) return;
  await handlePendingOp();
  const start = performance.now();
  let last = start;
  Atomics.store(ctrl, CTRL_AWAKE, 1);
  for (;;) {
    let state = Atomics.load(ctrl, CTRL_STATE);
    for (let i = 0; i < 4000 && state !== 1; i += 1) state = Atomics.load(ctrl, CTRL_STATE);
    if (state !== 1) {
      const left = last + STAY_MS - performance.now();
      if (left <= 0) break;
      Atomics.wait(ctrl, CTRL_STATE, state, left);
      continue;
    }
    await handlePendingOp();
    last = performance.now();
    if (last - start > TURN_MS) break;
  }
  keepLooking();
  Atomics.store(ctrl, CTRL_AWAKE, 0);
  // An access that began while this was still set sent no message.
  await handlePendingOp();
}

async function handlePendingOp() {"""),
    ("        opChain = opChain.then(() => handlePendingOp());\n      };", "        opChain = opChain.then(() => servePendingOps());\n      };"),
    # The disk is in files of 8 MB. With 8 of them open, an access to a ninth closes
    # one and opens another, which takes several times as long as the access: 256
    # open files are 2 GB. A system that allows fewer sets the number.
    ("maxOpenHandles = msg.isIOS ? 8 : 32;", "maxOpenHandles = 256;"),
    ("async function openExtent(extIdx, create) {", """function closeOldestHandle() {
  const [key, oldest] = openHandles.entries().next().value;
  openHandles.delete(key);
  try {
    if (oldest.dirty) oldest.handle.flush();
    oldest.handle.close();
  } catch (_) {}
}

async function openExtent(extIdx, create) {"""),
    ("""  while (openHandles.size >= maxOpenHandles) {
    const oldestKey = openHandles.keys().next().value;
    const oldest = openHandles.get(oldestKey);
    openHandles.delete(oldestKey);
    try {
      if (oldest.dirty) oldest.handle.flush();
      oldest.handle.close();
    } catch (_) {}
  }
""", "  while (openHandles.size >= maxOpenHandles) closeOldestHandle();\n"),
    ("  const handle = await createSyncAccessHandleWithRetry(fh);\n", """  let handle;
  while (!handle) {
    try {
      handle = await createSyncAccessHandleWithRetry(fh);
    } catch (err) {
      if (openHandles.size < 8) throw err;
      maxOpenHandles = Math.max(8, openHandles.size >> 1);
      while (openHandles.size >= maxOpenHandles) closeOldestHandle();
    }
  }
"""),
]

# WebKit compiles a piece of code twice, and frees the first version only after every
# thread of the page has collected its garbage. The emulator makes the cores that
# compile do so, but not the page, the disk's worker or a core with nothing to do. So
# the old versions piled up to the 336 MB that a page has for machine code. From then
# on WebKit could compile nothing, and everything new ran many times slower until the
# page was closed: after one large build, small programs took 5 to 20 times as long.
# Now a core that replaces code tells the others: the page and the disk's worker by a
# message, the cores, which never read messages, by a counter that they look at when
# they read the clock.
#
# What makes a thread collect is a large buffer that is given up at once (GARBAGE): WebKit
# counts its size. It has to be one that could grow: that is new memory from the system,
# which nobody writes to. A plain one can lie anywhere, and unless it begins at a page of
# its own, older WebKit writes 128 MB of zeros into it (seen on iOS 18.3, not on 26.6). All
# threads collect in the same moment: for a third of a second the page grew by hundreds of
# MB, and an iPhone XS Max with 1002 MB in the page ended it at 1594 MB.
#
# A core reads the clock some thousand times a second. Each time the browser made a view
# of the memory and three BigInts, and WebKit counts the emulator's memory as part of what
# a core uses: it collected such garbage only after some hundred MB of it, in each core.
# On phones that was 600 of the page's 1500 MB after some minutes of work. CLOCK is
# WebAssembly, so that a 64-bit number never becomes an object. A core also collects
# every 30 seconds, for what else is left behind.
#
# (module (import "e" "m" (memory 0 65536 shared)) (import "e" "n" (func $ms (param i32) (result f64)))
#   (func (export "c") (param $id i32) (param $precision i64) (param $at i32) (result i32)
#     (i64.store align=1 (local.get $at) (if (result i64) (local.get $id)
#       (then (i64.trunc_sat_f64_s (f64.nearest (f64.mul (call $ms (local.get $id)) (f64.const 1000000)))))
#       (else (i64.mul (i64.trunc_sat_f64_s (call $ms (local.get $id))) (i64.const 1000000)))))
#     (i32.const 0)))
CLOCK = """  const CLOCK = Uint8Array.from(atob('AGFzbQEAAAABDQJgAX8BfGADf35/AX8CEQIBZQFtAgMAgIAEAWUBbgAAAwIBAQcFAQFjAAEKLQErACACIAAEfiAAEABEAAAAAICELkGinvwGBSAAEAD8BkLAhD1+CzcAAEEACw=='), c => c.charCodeAt(0));
"""
GARBAGE = "new ArrayBuffer(128 << 20, { maxByteLength: 128 << 20 }).transferToFixedLength(0)"
COLLECT_HOST = [
    ("new ArrayBuffer(this.nudgeBytes);", "new ArrayBuffer(this.nudgeBytes, { maxByteLength: this.nudgeBytes });"),
    ("typeof ab.transfer === 'function'", "typeof ab.transferToFixedLength === 'function'"),
    ("ab.transfer(0);", "ab.transferToFixedLength(0);"),
    ("      this.cpuIndex = opts.cpuIndex || 0;\n", "      this.cpuIndex = opts.cpuIndex || 0;\n"
     "      this.asks = opts.mailbox || null; // [0]: no core's mailbox is there\n"
     "      this.asksSeen = 0;\n      this.collectedAt = 0;\n"),
    ("        this.gcNudges += 1;\n", """        this.gcNudges += 1;
        if (this.gcNudges % 4 === 0) {
          (this.others ??= new BroadcastChannel('collect')).postMessage(0);
          if (this.asks) Atomics.add(this.asks, 0, 1);
        }
"""),
    ("    _costFeedback() {", """    collectWhenAsked(wasi, offset) {
      const now = id => {
        const at = performance.now(), since = at - this.collectedAt;
        if (since >= 30000 || since >= 1000 && this.asks && this.asks[0] !== this.asksSeen) {
          this.asksSeen = this.asks ? this.asks[0] : 0;
          this.collectedAt = at;
          try {
            for (let i = 0; i < 32; i += 1) """ + GARBAGE + """;
          } catch (_) {}
        }
        return id ? Math.max(0, offset + at) : Date.now();
      };
      wasi.clock_time_get = new WebAssembly.Instance(new WebAssembly.Module(CLOCK), { e: { m: this.memory, n: now } }).exports.c;
    }

    _costFeedback() {"""),
    ("  class TinyArmJitHost {", CLOCK + "\n  class TinyArmJitHost {"),
]
COLLECT_CPU = [
    ("new TinyArmJitHost({ memory, cpuIndex, enabled: jitEnabled !== false });",
     "new TinyArmJitHost({ memory, cpuIndex, mailbox, enabled: jitEnabled !== false });"),
    ("    const instance = await WebAssembly.instantiate(wasmModule, {\n",
     "    if (jitHost) jitHost.collectWhenAsked(wasiImport, performance.timeOrigin - bootTimeOriginMs || 0);\n    const instance = await WebAssembly.instantiate(wasmModule, {\n"),
]
COLLECT_WORKER = [
    ("new TinyArmJitHost({memory: activeMemory, cpuIndex: 0, enabled: jitEnabled});",
     "new TinyArmJitHost({memory: activeMemory, cpuIndex: 0, mailbox, enabled: jitEnabled});"),
    ("    const wasmInstance = await WebAssembly.instantiate(wasmModule, importObj);\n",
     "    if (jitHost) jitHost.collectWhenAsked(importObj.wasi_snapshot_preview1, 0);\n"
     "    const wasmInstance = await WebAssembly.instantiate(wasmModule, importObj);\n"),
]
COLLECT_DISK = """
let collectedAt = 0;
new BroadcastChannel('collect').onmessage = () => {
  if (performance.now() - collectedAt < 1000) return;
  collectedAt = performance.now();
  try { """ + GARBAGE + """; } catch (_) {}
};
"""

# Code that is prepared ahead: many programs run the same code, and each start made
# its functions again. A library could hold them, found by their words. There is none
# here: it would hold code translated from Linux and from Alpine's packages, and it is
# neither published nor needed. files.json does not name one, so what follows does
# nothing: the machine makes the functions itself. RECORD_TO, the address to which a
# library's maker would send them, stays empty. It is here because the published files
# were tested with it, and this script makes exactly those.
LIBRARY_HOST = [
    ("      this.enabled = opts.enabled", "      this.lib = opts.lib || null;\n      this.enabled = opts.enabled"),
    ("    imports() {\n      return {\n", """    // The library's functions go into this core's table, behind the others.
    libTable() {
      const lib = this.lib;
      if (!lib || !this.enabled || !this.table) return -1;
      if (this.libBase === undefined) {
        try {
          const base = this.table.grow(lib.count, getStubFn());
          const b = new WebAssembly.Global({value: 'i32', mutable: false}, base);
          new WebAssembly.Instance(lib.module, {e: {m: this.memory, t: this.table, b}});
          this.libBase = base;
        } catch (err) {
          console.error('[tinyarm-jit] no library:', err);
          this.libBase = -1;
        }
      }
      return this.libBase;
    }

    // For making a library (library.py): what this core compiled, in pieces.
    record(ptr, len) {
      const piece = new Uint8Array(4 + len);
      new DataView(piece.buffer).setUint32(0, len, true);
      piece.set(new Uint8Array(this.memory.buffer, ptr, len), 4);
      (this.pieces ??= []).push(piece);
      this.pieceBytes = (this.pieceBytes || 0) + piece.length;
      if (this.pieceBytes < 200000) return;
      const request = new XMLHttpRequest();
      request.open('POST', RECORD_TO + '?' + this.cpuIndex, false);
      request.send(new Blob(this.pieces));
      this.pieces = [];
      this.pieceBytes = 0;
    }

    imports() {
      return {
        tinyarm_jit_lib_size: () => (this.lib ? this.lib.index.byteLength : 0),
        tinyarm_jit_lib_read: (ptr) => {
          new Uint8Array(this.memory.buffer, ptr >>> 0, this.lib.index.byteLength).set(new Uint8Array(this.lib.index));
        },
        tinyarm_jit_lib_table: () => this.libTable(),
        tinyarm_jit_rec_enabled: () => (RECORD_TO ? 1 : 0),
        tinyarm_jit_record: (ptr, len) => this.record(ptr >>> 0, len >>> 0),
"""),
]
LIBRARY_CPU = [
    ("  const { module: wasmModule, memory,", "  const { jitLib, module: wasmModule, memory,"),
    ("new TinyArmJitHost({ memory, cpuIndex,", "new TinyArmJitHost({ memory, cpuIndex, lib: jitLib,"),
]
LIBRARY_WORKER = [
    ("async function preSpawnCpuWorkers(", """let jitLib = null;
async function loadJitLib() {
  try {
    const get = async name => {
      const r = await fetch(name);
      if (!r.ok) throw new Error(name + ' ' + r.status);
      return r;
    };
    const r = await get('./jit-lib.idx'), reader = r.body.getReader();
    const index = new SharedArrayBuffer(+r.headers.get('content-length')); // one for all cores
    for (let at = 0;;) {
      const {done, value} = await reader.read();
      if (done) break;
      new Uint8Array(index).set(value, at);
      at += value.length;
    }
    const head = new Uint32Array(index, 0, 8);
    if (head[7] !== parseInt(self.WASM_TAG.slice(0, 8), 16)) throw new Error('made for another build');
    // Not compressed: WebKit compiles it while it comes only straight from the app.
    jitLib = {index, count: head[2], module: await WebAssembly.compileStreaming(get('./jit-lib.wasm'))};
  } catch (err) {
    console.warn('no code library:', err.message);
  }
}

async function preSpawnCpuWorkers("""),
    ("          module: wasmModule,\n", "          module: wasmModule,\n          jitLib,\n"),
    ("  const moduleImports = WebAssembly.Module.imports(wasmModule);\n",
     "  if (message.jitEnabled !== false) await loadJitLib();\n  const moduleImports = WebAssembly.Module.imports(wasmModule);\n"),
    ("new TinyArmJitHost({memory: activeMemory, cpuIndex: 0,", "new TinyArmJitHost({memory: activeMemory, cpuIndex: 0, lib: jitLib,"),
]

# A read or write of the disk took a new buffer each time. The emulator's workers
# never go back to their event loop, and WebKit frees such buffers only after some
# GB of them (its limit grows with the emulator's memory): 100 MB read from the disk
# were 100 MB more for the page, whatever memory the machine had. So the bytes go
# through one buffer. That is safe: they are in the machine's memory before the next
# read. A saved machine is read in pieces, or its memory would be needed twice.
BUFFERS = [
    ("class OpfsSyncFileInode {", """let ioBuffer = new Uint8Array(1 << 20);
function ioBytes(n) {
  if (n > ioBuffer.length) ioBuffer = new Uint8Array(n);
  return ioBuffer.subarray(0, n);
}

class OpfsSyncFileInode {"""),
    ("    const actual = Math.min(len, size - off);\n", "    const actual = Math.min(len, size - off, 4 << 20); // the emulator asks for the rest\n"),
    ("    const out = new Uint8Array(actual);\n", "    const out = ioBytes(actual);\n"),
]
# The same for what is written: a view of the machine's memory is enough, as every
# file copies the bytes before it returns.
SHIM_BUFFERS = [
    ("                const r = f.slice(e.buf, e.buf + e.buf_len),\n                  {ret: R, nwritten: a} = o.fds[t].fd_pwrite(r, n);",
     "                const r = f.subarray(e.buf, e.buf + e.buf_len),\n                  {ret: R, nwritten: a} = o.fds[t].fd_pwrite(r, n);"),
]

# The page says how much memory the machine gets (its setting). When the browser
# grants the emulator less than was asked for, the worker decides, as before.
# And the emulator gets all of its memory at the start, which costs nothing until it is
# written to. WebKit before iOS 27 writes zeros to what is added later: a machine with
# 1 GB that used 40 MB took 1.3 GB from its first second on.
MEMORY = [
    ("new WebAssembly.Memory({initial: 512, maximum: cap, shared: true})", "new WebAssembly.Memory({initial: cap, maximum: cap, shared: true})"),
    ("    : resolveDesktopGuestRamMiB(grantedWasmMiB);",
     "    : message.guestRamMiB && grantedWasmMiB * 16 >= (message.maxMemoryPages | 0) ? message.guestRamMiB : resolveDesktopGuestRamMiB(grantedWasmMiB);"),
]

# The phone's folders, served by the app: the emulator writes each 9P message of
# the machine's kernel to the file /pack/remote-9p and reads the answers from it.
# The page has them (page.html, "the phone's folders"). A read returns one whole
# answer, or nothing; its offset is how long it may wait, in microseconds.
#
# Linux looks up every part of a path again in every call: unpacking one small
# file is 24 lookups, and a trip to the app takes about a millisecond. So what was
# answered in the last tenth of a second is answered here again: names and
# attributes, and what cannot fail (a second number for the same file, giving a
# number back). The app gets those messages too, later and "quiet". A change that
# the machine makes ends what is known of the file, and nothing is learned until
# it is answered; a change on the phone is seen a tenth of a second later at most.
PHONE_FILES = [
    ("class ChunkedMemoryInode {", """const KEEP_MS = 100, KNOWN = 5000;
const [LOPEN, LCREATE, SYMLINK, MKNOD, GETATTR, SETATTR, MKDIR, UNLINKAT, VERSION, ATTACH, WALK, WRITE, CLUNK] =
  [12, 14, 16, 18, 24, 26, 72, 76, 100, 104, 110, 118, 120];
// statfs, readlink, readdir, fsync, lock, getlock, flush, read
const CHANGES_NOTHING = new Set([8, 22, 40, 50, 52, 54, 108, 116]);
const text = new TextDecoder();

class PhoneFiles extends Fd {
  constructor({sab, port}) {
    super();
    this.at = new Int32Array(sab, 0, 2); // 0: read up to here, 1: written up to here
    this.ring = new Uint8Array(sab, 8);
    this.port = port;
    this.own = []; // answers made here
    this.asked = new Map(); // tag -> the message, for what its answer tells
    this.files = new Map(); // number -> file (its qid's path)
    this.names = new Map(); // folder/name -> {until, file}
    this.attributes = new Map(); // file -> {until, answer}
    this.changes = 0;
    this.changing = 0; // changes without an answer yet
  }

  stat() {
    return new wasi.Filestat(0x200009n, wasi.FILETYPE_REGULAR_FILE, 0n);
  }

  path_open() {
    return {ret: wasi.ERRNO_SUCCESS, fd_obj: this};
  }

  fd_fdstat_get() {
    const fdstat = new wasi.Fdstat(wasi.FILETYPE_REGULAR_FILE, 0);
    fdstat.fs_rights_base = 0x1fffffffn;
    fdstat.fs_rights_inherited = 0n;
    return {ret: wasi.ERRNO_SUCCESS, fdstat};
  }

  fd_filestat_get() {
    return {ret: wasi.ERRNO_SUCCESS, filestat: this.stat()};
  }

  fd_pwrite(data) {
    const message = new Uint8Array(data), view = new DataView(message.buffer); // a copy, not in shared memory
    const kind = message[4], tag = view.getUint16(5, true);
    const m = {kind, number: message.length < 11 ? -1 : view.getUint32(7, true)};
    m.file = this.files.get(m.number);
    const answer = this.answer(m, message, view);
    if (answer) {
      answer.set(message.subarray(5, 7), 5);
      this.own.push(answer);
    } else {
      this.asked.set(tag, m);
    }
    if (!answer || kind !== GETATTR) this.port.postMessage({message: message.buffer, quiet: !!answer}, [message.buffer]);
    return {ret: wasi.ERRNO_SUCCESS, nwritten: data.length};
  }

  // The answer, when it is known. If not, `m` gets what learn needs.
  answer(m, message, view) {
    const now = performance.now(), fresh = v => v && now < v.until ? v : undefined;
    const name = at => m.file + '/' + text.decode(message.subarray(at + 2, at + 2 + view.getUint16(at, true)));
    switch (m.kind) {
      case CLUNK:
        this.files.delete(m.number);
        return Uint8Array.of(7, 0, 0, 0, CLUNK + 1, 0, 0);
      case GETATTR:
        m.changes = this.changes;
        return fresh(this.attributes.get(m.file))?.answer.slice();
      case WALK: {
        m.number = view.getUint32(11, true); // the new one
        m.names = view.getUint16(15, true);
        m.changes = this.changes;
        if (m.file === undefined) this.files.delete(m.number);
        if (m.names === 0) {
          if (m.file === undefined) return;
          this.files.set(m.number, m.file);
          return Uint8Array.of(9, 0, 0, 0, WALK + 1, 0, 0, 0, 0);
        }
        if (m.names > 1 || m.file === undefined) return;
        m.name = name(17);
        const found = fresh(this.names.get(m.name)), attributes = found && fresh(this.attributes.get(found.file));
        if (!attributes) return;
        this.files.set(m.number, found.file);
        return Uint8Array.of(22, 0, 0, 0, WALK + 1, 0, 0, 1, 0, ...attributes.answer.subarray(15, 28)); // its qid
      }
      case VERSION:
        this.files.clear();
        break;
      case LOPEN:
        m.quiet = !(view.getUint32(11, true) & 0x200); // not emptied by it
        break;
      case LCREATE: case SYMLINK: case MKNOD: case MKDIR: case UNLINKAT:
        m.name = name(11);
    }
    if (m.quiet || CHANGES_NOTHING.has(m.kind)) return;
    this.changed(m);
    m.changes = this.changes;
    m.changed = true;
    this.changing++;
  }

  changed(m) {
    this.changes++;
    const known = m.file !== undefined && (m.name !== undefined || m.kind === WRITE || m.kind === SETATTR || m.kind === LOPEN);
    if (!known || this.names.size > KNOWN || this.attributes.size > KNOWN) { // renames too
      this.names.clear();
      this.attributes.clear();
      return;
    }
    this.attributes.delete(m.file);
    if (m.name === undefined) return;
    this.attributes.delete(this.names.get(m.name)?.file);
    this.names.delete(m.name);
  }

  // What an answer of the app tells. Before the one to a walk or a change comes
  // one to a getattr that the page asked along (tag 0xfffe).
  learn(answer) {
    const view = new DataView(answer.buffer, answer.byteOffset), tag = view.getUint16(5, true), kind = answer[4];
    if (tag === 0xfffe) {
      this.along = answer;
      return false;
    }
    const along = this.along, m = this.asked.get(tag);
    this.along = undefined;
    if (!m) return true;
    this.asked.delete(tag);
    let sure = m.changes === this.changes; // no other change meanwhile
    if (m.changed) {
      this.changed(m);
      this.changing--;
    }
    sure &&= this.changing === 0; // nor one that may come at any moment
    if (kind === 7) return true;
    const until = performance.now() + KEEP_MS, qid = at => String(view.getBigUint64(at + 5, true));
    let file = m.file, attributes = along;
    if (m.kind === GETATTR) {
      file = qid(15);
      attributes = answer;
    } else if (m.kind === ATTACH || m.kind === LCREATE) {
      file = qid(7);
    } else if (m.kind === WALK) {
      if (view.getUint16(7, true) !== m.names || m.names === 0) return true;
      file = qid(9 + 13 * (m.names - 1));
    }
    if (m.kind === GETATTR || m.kind === ATTACH || m.kind === LCREATE || m.kind === WALK) this.files.set(m.number, file);
    if (!sure || !attributes || file === undefined) return true;
    this.attributes.set(file, {until, answer: attributes});
    if (m.name !== undefined && (m.kind === WALK || m.kind === LCREATE)) this.names.set(m.name, {until, file});
    return true;
  }

  fd_pread(size, wait) {
    if (this.own.length) return {ret: wasi.ERRNO_SUCCESS, data: this.own.shift()};
    let data;
    do data = this.next(size, wait); while (data.length && !this.learn(data));
    return {ret: wasi.ERRNO_SUCCESS, data};
  }

  next(size, wait) {
    const {at, ring} = this, from = Atomics.load(at, 0);
    if (Atomics.load(at, 1) === from && wait > 0n) Atomics.wait(at, 1, from, Number(wait) / 1000);
    if (Atomics.load(at, 1) === from) return new Uint8Array(0);
    const byte = i => ring[(from + i) % ring.length];
    const length = byte(0) | byte(1) << 8 | byte(2) << 16 | byte(3) << 24;
    const data = new Uint8Array(Math.min(length, size)), first = Math.min(data.length, ring.length - from);
    data.set(ring.subarray(from, from + first));
    data.set(ring.subarray(0, data.length - first), first);
    Atomics.store(at, 0, (from + length) % ring.length);
    return data;
  }
}

class ChunkedMemoryInode {"""),
    ("    if (dataDiskInode) {\n      packContents.set('data.img', dataDiskInode);\n    }\n",
     "    if (dataDiskInode) {\n      packContents.set('data.img', dataDiskInode);\n    }\n"
     "    if (message.phoneFiles) packContents.set('remote-9p', new PhoneFiles(message.phoneFiles));\n"),
    # A saved machine goes on only with the files its kernel holds on the phone.
    ("    mac: message.mac || '',\n    wasmTag,\n",
     "    mac: message.mac || '',\n    phoneFiles: !!message.phoneFiles,\n    wasmTag,\n"),
    ("      snapMeta.wasmTag === snapshotMetaTemplate.wasmTag &&\n",
     "      snapMeta.wasmTag === snapshotMetaTemplate.wasmTag &&\n"
     "      !!snapMeta.phoneFiles === snapshotMetaTemplate.phoneFiles &&\n"
     "      (!message.phoneFiles || message.phoneFiles.kept) &&\n"),
]


def edit(text: str, changes: list[tuple[str, str]]) -> str:
    for old, new in changes:
        assert old in text, old
        text = text.replace(old, new)
    return text


def changed(project: str, text: str, *changes: list[tuple[str, str]], before: str = "") -> str:
    return NOTICE % project + before + edit(text, [c for part in changes for c in part])


def pack_piece(job: tuple[str, str]) -> None:
    src, dst = job
    with open(src, "rb") as f, open(dst, "wb") as g, gzip.GzipFile("", "wb", 6, g, mtime=0) as z:
        shutil.copyfileobj(f, z, 1 << 20)


def add_workers(web: Path, arm: Path, files: Path) -> None:
    """The emulator and the scripts that run it."""
    wasm = (arm / "tinyarm.wasm").read_bytes()
    (files / "tinyarm.wasm").write_bytes(wasm)
    tag = f"self.WASM_TAG = '{hashlib.sha256(wasm).hexdigest()[:16]}';\n"
    (files / "microterm-worker.js").write_text(changed(
        "xlab/MicroTerm", (web / "microterm-worker.js").read_text(),
        WORKER, CPU_DISK, MEMORY, BUFFERS, PHONE_FILES, COLLECT_WORKER, LIBRARY_WORKER, before=SHIM + tag))
    (files / "microterm-cpu-worker.js").write_text(changed(
        "xlab/MicroTerm", (web / "microterm-cpu-worker.js").read_text(), COLLECT_CPU, LIBRARY_CPU, before=SHIM))
    (files / "opfs-disk-worker.js").write_text(changed(
        "xlab/MicroTerm", (web / "opfs-disk-worker.js").read_text(), DISK_WORKER, before=SHIM) + COLLECT_DISK)
    (files / "tinyarm-jit.js").write_text(changed(
        "xlab/TinyARM", (arm / "tinyarm-jit.js").read_text(), COLLECT_HOST, LIBRARY_HOST, before='const RECORD_TO = "";\n'))
    (files / "browser_wasi_shim").mkdir()
    shutil.copyfile(arm / "browser_wasi_shim/wasi_defs.js", files / "browser_wasi_shim/wasi_defs.js")
    (files / "browser_wasi_shim/index.js").write_text(changed(
        "bjorn3/browser_wasi_shim", (arm / "browser_wasi_shim/index.js").read_text(), SHIM_BUFFERS))


def add_image(work: Path, files: Path) -> dict:
    """The kernel, the boot image in gzip pieces and the empty disk; what the page is told of them."""
    pack = work / "pack"
    manifest = json.loads((pack / "manifest.json").read_text())
    shutil.copyfile(work / "template.gz", files / "microterm-ext4-template.mtsparse.gz")
    jobs = []
    pieces = [manifest["kernel"], *manifest["rootfs"]["chunks"]]
    for entry in pieces:
        name = Path(entry["file"]).name + ".gz"
        jobs.append((str(pack / entry["file"]), str(files / name)))
        entry["file"] = name
    shutil.copyfile(pack / manifest["config"]["file"], files / "config")
    manifest["config"]["file"] = "config"
    with ProcessPoolExecutor() as pool:
        list(pool.map(pack_piece, jobs))
    for entry in pieces:
        entry["compressedBytes"] = (files / entry["file"]).stat().st_size
    return manifest


def main() -> None:
    if len(sys.argv) not in (4, 5):
        sys.exit(__doc__)
    microterm, tinyarm, out = map(Path, sys.argv[1:4])
    files = out / "files"
    if files.exists():
        sys.exit(f"{files} is there already: move it away first")
    files.mkdir(parents=True)
    add_workers(microterm / "webapp/public/tinyarm", tinyarm / "zig-out/web", files)
    import subprocess
    delta = Path(__file__).resolve().parents[1] / "patches/s16-web.patch"
    subprocess.run(["patch", "-s", "-p2", "-i", str(delta)], cwd=files, check=True)
    manifest = add_image(Path(sys.argv[4]), files) if len(sys.argv) == 5 else None
    listing = {}
    for f in sorted(p for p in files.rglob("*") if p.is_file()):
        data = f.read_bytes()
        listing[str(f.relative_to(files))] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
        print(hashlib.sha256(data).hexdigest(), f"{len(data):9}", f.relative_to(files))
    if manifest:
        (out / "files.json").write_text(json.dumps({"manifest": manifest, "files": listing}, indent=1))
        total = sum(v["bytes"] for v in listing.values())
        print(f"{len(listing)} files, {total / 1e6:.0f} MB to download, version {manifest['version']}")


if __name__ == "__main__":
    main()
