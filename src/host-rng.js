// Enhanced: host CSPRNG for both WASI adapters. No generated data is logged.
function installHostRandom(wasi, memory, counters, cpu) {
  const index = cpu * 4;
  Atomics.store(counters, index, 1);
  wasi.random_get = (ptr, n) => {
    n >>>= 0;
    Atomics.add(counters, index + 1, 1);
    let tmp;
    try {
      const dst = new Uint8Array(memory().buffer, ptr >>> 0, n);
      tmp = new Uint8Array(Math.min(n, 65536));
      for (let off = 0; off < n; off += tmp.length) {
        const part = tmp.subarray(0, n - off);
        crypto.getRandomValues(part);
        dst.set(part, off);
      }
      Atomics.add(counters, index + 2, n);
      return 0;
    } catch (_) {
      Atomics.add(counters, index + 3, 1);
      return 29; // WASI ERRNO_IO: no insecure fallback
    } finally {
      if (tmp) tmp.fill(0);
    }
  };
}
