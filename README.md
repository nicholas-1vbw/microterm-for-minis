# MicroTerm Enhanced

Fork of [MicroTerm for Minis](https://github.com/xwl2256-commits/microterm-for-minis). The provider version follows upstream. Fork revisions are Git commits, not upstream releases. This branch has one installer, one manifest and one emulator. The asset source is the root of `enhanced`; the upstream loader resolves `files.json` and `files/` there.

**Existing Enhanced users:** back up your files and import the URL below into the existing provider. Do not delete your computer. The disk ID is preserved. The first start needs a connection to populate the external Worker cache. The two old default URLs migrate at runtime; custom mirrors must serve this fork's files. For an update with the same version number, re-import the installer if its file changed, then run the computer test to refresh `files.json` and its assets. If the installer is unchanged, the computer test alone is enough. A different Wasm build cold boots rather than resuming an incompatible snapshot.

Run Alpine Linux (arm64) locally in [Minis](https://github.com/OpenMinis/OpenMinis) on iPhone. This independent computer provider adapts the browser workers from [MicroTerm](https://trylle.com/xlab/microterm) and the [TinyARM](https://trylle.com/xlab/tinyarm) emulator by xlab. It is not an official release of either project. No remote machine is required.

## Enhanced features

- WASI deadline scheduling and a guarded SMP monotonic clock, including under JIT collection. Run `mt-clock` as a standalone chat command to inspect the mode.
- ARM SMCCC virtual TRNG backed by Web Crypto via WASI. `mt-rng` reports per-Worker counters, not generated data. This is a host CSPRNG, not a certified physical TRNG. Linux can use its built-in `smccc_trng` driver. The kernel and guest PID 1 are unchanged.
- Cold boot fills separate `/chosen/rng-seed` and `/chosen/kaslr-seed` values in guest RAM with Web Crypto. Generation failures abort the boot. No seeds are stored in the build.
- Snapshot restore rotates the VM Generation ID before starting the virtual CPUs. Before accepting new commands, the provider waits for the VMGenID IRQ to complete with successful host reads and a new Linux 7.4 reseed notification on HVC0. Missing confirmation (including when console notices are suppressed) rejects that resume. The next launch may cold boot. This does not freeze tasks already running inside the snapshot, or force application-private generators to reseed. Test before using with a different kernel.

### Reclaiming disk space

- Linux DISCARD requests now reach the persistent OPFS data disk. Deleting files makes space reusable in Linux; the backing files shrink when TRIM runs. The guest's existing periodic TRIM can do this while the VM is running. To request it immediately on the bundled Alpine system, run `fstrim -v /proc/1/root/run/data` as root; this targets the ext4 data mount, not the overlay at `/`.
- TRIM removes fully discarded extent files and truncates discarded tails. It leaves free ranges in the middle of a file alone. The virtual capacity, 8 MiB extent format and existing disks are unchanged. This is not a reset and does not clear snapshots or caches.
- `fstrim` reports what Linux submitted, not how many bytes OPFS or iOS reclaimed. Snapshots are counted separately from the data disk. There is no new button in Minis Settings.

## Install

1. In a compatible iOS build of Minis, open **Settings → Computers → + → Add a Custom Computer Provider**. Review [provider.js](provider.js) and import this address:

   ```text
   https://raw.githubusercontent.com/nicholas-1vbw/microterm-for-minis/enhanced/provider.js
   ```

2. Add a computer using **MicroTerm Enhanced**. **Enable Phone Network before running the first command.** It is off by default. Initial setup needs it to install bash, curl and networking tools, even if the built-in test passes without it.
3. Select the computer in a chat. Run `uname -m` (expect `aarch64`) and `cat /etc/alpine-release`. To add tools, run `apk add python3 nodejs npm git`.

Use Wi-Fi for setup. The first start fetches about 14 MB from this repo, then the Alpine minirootfs and packages from [Alpine Linux](https://alpinelinux.org/) or your configured mirror. Only use sources you trust: a checksum in a downloaded manifest detects corruption, not a malicious publisher.

## 1.0.4 — less memory when paused and resumed

Memory that the Linux machine had used once stayed with the page for good, also when Linux had long freed it, and pausing the computer read and wrote all of it. 1.0.4 adds a memory balloon (virtio) to the emulator and its Linux driver to the kernel:

- A machine with more than 512 MB lends the rest to the page while it does not need it, instead of filling it with copies of files. It takes memory back by itself when a program needs it. About ten seconds after the last command, what is free is lent again, but never what a program in the background uses.
- Before a pause the machine drops its copies of files and lends nearly all it has free. That memory is neither saved nor brought back, so the saved machine is smaller and the resumed page starts smaller. If a program fills the memory, there is little to lend and little changes.
- Linux keeps its page cache in generations (`CONFIG_LRU_GEN`), and protects the files used in the last second from being dropped under pressure.

Measured in WebKit on a Mac, four cores, the same load with both versions. The page is measured three seconds after it was resumed; an iPhone will differ:

| Paused after | Saved machine, 1.0.3 → 1.0.4 | Page after resuming, 1.0.3 → 1.0.4 |
|---|---|---|
| 1 GB machine, 480 MB of files written and read | 768 → 153 MB | 936 → 358 MB |
| 1 GB machine, a program that used 834 MB | 1062 → 94 MB | 1201 → 285 MB |
| 0.5 GB machine, 480 MB of files written and read | 503 → 143 MB | 700 → 346 MB |
| 0.5 GB machine, a program that used 322 MB | 515 → 133 MB | 682 → 326 MB |

In return the first commands after a resume read their files from the disk again (2.4 s instead of 1.8 s for the same check).

The Alpine system, the boot image, the disk format, the four-core default, guest address randomization and permissions are unchanged. No precompiled guest code library is bundled. **The kernel is new, so finish running jobs before updating:** a machine saved by an earlier version is not resumed; the computer starts anew from its disk. The new page also works with the emulator files of 1.0.3, and the page of 1.0.3 with the new files; nothing is lent then.

## 1.0.3 — JIT reuse for repeated commands

The s16 engine keeps hot-code counters across decode-cache evictions and can reuse compiled regions when the same code returns at the same guest address on different physical pages. WebKit without `URLPattern` uses smaller compilation units to limit compilation pauses. The engine budgets up to 16,384 compiled slots across cores only on this older WebKit path. Other hosts keep the 1.0.2 slot limits.

This targets repeated work, not a guaranteed speedup. Cold starts and some multicore workloads can take longer. The four-core default, guest address randomization, permissions, Alpine system and persistent disk format are unchanged. No precompiled guest code library is bundled. Finish running jobs before updating: existing in-memory snapshots will not resume on the new engine.

## Requirements

- **iOS 18.2 or later.** Older systems lack a WebAssembly feature the emulator is made of; the provider says so before it downloads anything.
- **iOS 26:** builds of Minis up to 1.17 (30) and of Minis Bot up to 1.17 (28) stop with "the page is not isolated: no shared memory". This needs a later build of the app; no setting helps.
- iOS 18.2–18.x and iOS 27: works with these builds.
- **iOS 27.0 to 27.2 on an iPhone 13 or later:** up to version 1.0.1 of this provider the computer ended right after it started, because of a [bug in WebKit](https://bugs.webkit.org/show_bug.cgi?id=325447) that iOS 27.3 has corrected. Since 1.0.2 the provider avoids it, with little loss of speed. If you turned **JIT Compilation** off because of that, turn it on again.
- 1.0.4 was tested in WebKit on a Mac only, not on an iPhone. 1.0.2 was tested on a virtual iPhone (iOS 26.6), its emulator files also on an iPhone XS Max (iOS 18.3), and an earlier version on an iPhone with iOS 27.3. We had no iPhone with iOS 27.0 to 27.2 for a test.

## Update

**Back up important files first and use a recent Minis build with the `minis.files` bridge.** In a test without that bridge, both 1.0.2 and 1.0.3 could reuse a stale snapshot after an abrupt page termination, losing changes made after resume. This was not observed with the current bridge.

Open one of its computers in **Settings → Computers**, then **Provider File → Check for Updates** (in builds of Minis without that, import the address again). Each computer then fetches the emulator files of the new version by itself at its next start (about 8 MB for 1.0.4, as the kernel changed too). Installed packages and files stay. Programs that ran in the computer when it was paused are not brought back that one time. Without a network, or if the new files do not start, the computer goes on with the files it has.

## What changed from upstream

| Area | Adaptation for Minis |
|---|---|
| Interface | Replaced the standalone web terminal UI with a Minis computer provider and embedded page. A guest agent carries separate command streams, exit codes, cancellation and interactive terminal sessions. |
| Files | Added a virtio 9P bridge to authorized chat folders, with a WebDAV fallback. The persistent ext4 disk uses browser storage. Disk I/O is batched and the disk template allows more inodes. |
| Network | Instead of the upstream WebSocket networking service, active commands use the phone for outbound TCP, UDP and ping. No inbound ports, multicast or QUIC. Phone commands also use the Minis bridge. |
| Startup | A small boot image starts the guest agent. Alpine is installed on a new disk rather than bundled. Linux uses a configuration with FUSE, a memory balloon and the multi-generation LRU, one small patch to the balloon driver ([sources/patches](sources/patches)) and the `-minis.2` local suffix. |
| Execution | Modified TinyARM scheduling and Wasm code generation, worker buffer reuse, memory allocation and limits, a memory balloon, the clock, garbage collection and snapshot handling. This distribution omits the optional precompiled code cache; programs may start more slowly. |

## Limits and data

Guest memory is 0.5–1 GB, and always 0.5 GB before iOS 26. **Memory (GB)** left empty means 1, or 0.5 on an iPhone with 4 GB (app builds that do not tell the phone's memory: 1, so set 0.5 there yourself). On iOS 26 and later a computer made with 1.0.1 or earlier keeps its 1 GB after an update: on an iPhone with 4 GB, clear the field. The emulator and the compiled programs take 0.6 to 0.7 GB more. iOS ends the page above 2 GB since iOS 26, and above 1.5 GB before. With 1.0.2, installing and running 52 common commands took 1.2 GB at most, with 0.5 GB on iOS 18.3 as well as with 1 GB on iOS 26.6; there, pausing the idle computer took 1.6 GB for a moment. If iOS still ends the page, reduce memory or CPU cores. Prefer `apk` packages to large builds. The guest pauses after about five idle minutes; do not rely on background jobs. Installed packages and files on the guest disk persist between starts. **Deleting the computer deletes its disk.** Back up important files first.

This provider can run commands, access authorized chat files and invoke phone commands. Review the code and permissions before importing.

## If something goes wrong

- **It ends while it starts.** The same start then goes on with less: first without tail calls between compiled programs, which costs little, and only if that ends too without JIT compilation, several times as slow; the first command says so. Everything is tried again after a week, or as soon as you turn **JIT Compilation** off, save, turn it on and save.
- **The phone gets hot.** Emulating a processor keeps the phone's processor busy: a build of 13 minutes warmed the battery of an iPhone XS Max from 31.5 to 35.8 °C. Prefer packages to builds, and take the phone off the charger and out of its case for long jobs.
- **`SSL certificate problem`.** A proxy app on the phone that decrypts HTTPS also decrypts this computer's connections, and Alpine does not know its certificate. Leave those hosts out of the decryption, or add the certificate: `cat proxy.crt >> /etc/ssl/certs/ca-certificates.crt`.
- **`go build` takes very long the first time**: about 13 minutes for the smallest program on an iPhone XS Max. Later builds are much faster.

## Attribution and source

See [third-party notices and pinned upstream revisions](licenses/NOTICE.md), [source archives and build settings](sources/README.md) and the [Apache 2.0 license](LICENSE). Third-party components retain their respective licenses. Source for the provider, guest agent, image recipe, tests and the patches to the pinned upstream projects is in `src/`, `patches/`, `tests/` and `scripts/`; the patch to Linux (GPL-2.0) is in `sources/patches/`. See [BUILDING.md](BUILDING.md). The release still contains prebuilt emulator and boot artifacts; a fresh build is needed for their changes.
