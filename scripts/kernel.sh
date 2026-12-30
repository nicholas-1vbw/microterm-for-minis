#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# Builds only the Linux kernel of files/bzImage.gz from its source:
#
#   ./scripts/kernel.sh OUT
#
# Input: Linux 7.4 from kernel.org (its SHA-256 is checked), the patches in
# sources/patches, sources/linux_arm64_config, and the `linux-aarch64-dev` stage of
# sources/Dockerfile. OUT is a new folder; it gets bzImage, System.map, the final
# kernel configuration (config-final) and bzImage.gz.
#
# Needs docker with buildx that can run linux/arm64, and python3. It takes some
# minutes. The kernel holds the time of its build, so its sum differs each time.
#
# LINUX_MIRROR: another address in place of https://cdn.kernel.org/pub/linux/kernel
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
[ $# = 1 ] || { echo "usage: kernel.sh OUT" >&2; exit 1; }
[ ! -e "$1" ] || { echo "kernel.sh: $1 is there already: give a new folder" >&2; exit 1; }
mkdir -p "$1"
OUT=$(cd "$1" && pwd)
WORK=$(mktemp -d "$OUT/.work.XXXXXX")
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/assets/patches/linux" "$WORK/assets/config/tinyarm" "$WORK/empty"
cp "$ROOT"/sources/patches/*.patch "$WORK/assets/patches/linux/"
cp "$ROOT/sources/linux_arm64_config" "$WORK/assets/config/tinyarm/"
sed "s#https://cdn.kernel.org/pub/linux/kernel#${LINUX_MIRROR:-https://cdn.kernel.org/pub/linux/kernel}#" \
  "$ROOT/sources/Dockerfile" > "$WORK/Dockerfile"
cat >> "$WORK/Dockerfile" <<'STAGE'

FROM scratch AS kernel-only
COPY --from=linux-aarch64-dev /out/ /
COPY --from=linux-aarch64-dev /work-buildlinux/linux/.config /config-final
STAGE
docker buildx build --platform linux/arm64 --target kernel-only \
  --build-context assets="$WORK/assets" --build-arg LINUX_LOCALVERSION=-minis.2 \
  -f "$WORK/Dockerfile" -o "type=local,dest=$OUT" "$WORK/empty"
python3 - "$OUT" <<'PACK'
import gzip, hashlib, sys
from pathlib import Path

out = Path(sys.argv[1])
raw = (out / "bzImage").read_bytes()
with open(out / "bzImage.gz", "wb") as f, gzip.GzipFile("", "wb", 6, f, mtime=0) as z:
    z.write(raw)
packed = (out / "bzImage.gz").read_bytes()
print("bzImage   ", len(raw), hashlib.sha256(raw).hexdigest())
print("bzImage.gz", len(packed), hashlib.sha256(packed).hexdigest())
PACK
