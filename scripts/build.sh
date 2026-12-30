#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# Builds the files of MicroTerm for Minis (unofficial) from source.
#
#   ./build.sh emulator OUT   the emulator and its workers: tinyarm.wasm, the four
#                             scripts that run it, browser_wasi_shim
#   ./build.sh all OUT        also the agent, the kernel, the boot image, the empty
#                             disk and files.json: all that provider.js downloads
#
# Only the kernel: kernel.sh.
#
# OUT is a new folder. What goes to the phone is in OUT/files (and OUT/files.json);
# OUT/work has everything between, the caches of Zig included, and can be deleted.
#
# Needs: git, python3 (3.9 or later), Zig 0.17.0; for `all` also Go 1.26.1, docker
# with buildx that can run linux/arm64, and some GB of disk. The kernel takes some
# minutes. Nothing outside OUT is written, apart from docker's own images and the
# caches of Go.
#
# MICROTERM_DIR, TINYARM_DIR: checkouts that are here already. Without them the
# pinned revisions are fetched. Either way only what was committed at these
# revisions is used.
#
# EXPECT: a files.json to compare with. `emulator` gives the same bytes each time:
#   EXPECT=../files.json ./build.sh emulator /tmp/out
# The parts that `all` adds hold times (of the build, of files in the image), so
# their sums differ from build to build.
set -euo pipefail
cd "$(dirname "$0")"
HERE=$PWD
MICROTERM_URL=https://trylle.com/xlab/microterm.git
MICROTERM_REV=50dbd867c0a890b60872ab14c35211cfe0297367
TINYARM_URL=https://trylle.com/xlab/tinyarm.git
TINYARM_REV=3a686c7bf24facc2fe572c71d1acc54e770bb209
ZIG_VERSION=0.17.0

fail() { echo "build.sh: $*" >&2; exit 1; }
[ $# = 2 ] && { [ "$1" = emulator ] || [ "$1" = all ]; } || fail "usage: build.sh emulator|all OUT"
WHAT=$1
case $2 in /*) OUT=$2 ;; *) OUT=${OLDPWD:-$PWD}/$2 ;; esac
[ ! -e "$OUT" ] || fail "$OUT is there already: give a new folder"
if [ -n "${EXPECT:-}" ]; then
  case $EXPECT in /*) ;; *) EXPECT=${OLDPWD:-$PWD}/$EXPECT ;; esac
  [ -f "$EXPECT" ] || fail "there is no $EXPECT"
fi
need() { command -v "$1" >/dev/null || fail "$1 is needed"; }
need git; need python3; need zig; need patch
[ "$(zig version)" = "$ZIG_VERSION" ] || fail "Zig $ZIG_VERSION is needed, this is $(zig version)"
if [ "$WHAT" = all ]; then need go; need docker; fi
mkdir -p "$OUT/work"
OUT="$(cd "$OUT" && pwd)"; WORK=$OUT/work

# take NAME URL REVISION [CHECKOUT]: the files of that revision, without its history
take() {
  local from=${4:-}
  if [ -z "$from" ]; then
    from=$WORK/$1.git
    git init -q --bare "$from"
    git -C "$from" fetch -q --depth 1 "$2" "$3"
  fi
  git -C "$from" cat-file -e "$3^{commit}" 2>/dev/null || fail "$from does not have revision $3"
  mkdir "$WORK/$1"
  GIT_LFS_SKIP_SMUDGE=1 git -C "$from" archive "$3" | tar -x -C "$WORK/$1"
}
echo "==> sources"
take microterm "$MICROTERM_URL" "$MICROTERM_REV" "${MICROTERM_DIR:-}"
take tinyarm "$TINYARM_URL" "$TINYARM_REV" "${TINYARM_DIR:-}"

echo "==> emulator"
patch -s -d "$WORK/tinyarm" -p1 < "$HERE/../patches/emulator.patch"
patch -s -d "$WORK/tinyarm" -p1 < "$HERE/../patches/s16.patch"
patch -s -d "$WORK/tinyarm" -p1 < "$HERE/../patches/balloon.patch"
(cd "$WORK/tinyarm" &&
  ZIG_LOCAL_CACHE_DIR="$WORK/zig-local" ZIG_GLOBAL_CACHE_DIR="$WORK/zig-global" zig build web -Dwasm-jit=true)

if [ "$WHAT" = all ]; then
  echo "==> the agent and the image it is in"
  mkdir "$WORK/image"
  (cd "$HERE/../src/agent" && GOOS=linux GOARCH=arm64 CGO_ENABLED=0 \
    go build -trimpath -buildvcs=false -ldflags='-s -w' -o "$WORK/image/minis-agent" .)
  cp "$HERE/../src/image/Dockerfile" "$WORK/image/"
  docker build -q --platform linux/arm64 -t minis-microterm:latest "$WORK/image"

  echo "==> kernel, boot image and empty disk"
  # The kernel: FUSE for the phone's folders over WebDAV, a memory balloon and the page
  # cache in generations, with the change in sources/patches (GPL-2.0).
  cp "$HERE/../sources/linux_arm64_config" "$WORK/tinyarm/layers-converter/assets/config/tinyarm/linux_arm64_config"
  cp "$HERE"/../sources/patches/*.patch "$WORK/tinyarm/layers-converter/assets/patches/linux/"
  python3 - "$WORK" <<'EDITS'
import sys
from pathlib import Path

def edit(name, old, new):
    path = Path(sys.argv[1]) / name
    text = path.read_text()
    assert text.count(old) == 1, (name, old)
    path.write_text(text.replace(old, new))

# A new disk has no shell yet: what must start is the agent.
edit("microterm/scripts/init-overlay/datadisk.go",
     'exec.Command("/bin/sh", "-c", "test -x /sbin/init && test -x /usr/local/bin/microterm-ctl")',
     'exec.Command("/usr/local/bin/minis-agent", "--check")')
# 1,310,720 files on the 64 GB disk (2560 for each 128 MB) instead of 524,288. A
# disk keeps the number for each 128 MB that it was made with.
edit("microterm/scripts/init-overlay/datadisk.go", '"-i", "65536"', '"-i", "52428"')
edit("microterm/scripts/build-ext4-template.sh", "-b 4096 -i 65536 -m 1", "-b 4096 -N 2560 -m 1")
EDITS
  EXT4_TEMPLATE_DOCKER_IMAGE=alpine:3.25 "$WORK/microterm/scripts/build-ext4-template.sh" "$WORK/disk/template.gz"
  mv "$WORK/disk/template.gz" "$WORK/template.gz"
  mkdir "$WORK/tmp"
  TINYARM_DIR="$WORK/tinyarm" TMPDIR="$WORK/tmp" PACK_NO_RUNC=1 VM_MEMORY_SIZE_MB=1024 VM_CONSOLES=2 VM_PORTS=4 \
    VM_CONFIG_EXTRA="    balloon: true," BROTLI_LEVEL=0 LINUX_LOCALVERSION=-minis.2 LABEL="Minis machine" \
    "$WORK/microterm/scripts/bake-pack.sh" --image minis-microterm:latest --name minis-machine "$WORK/pack"
fi

echo "==> files"
if [ "$WHAT" = all ]; then
  python3 -B "$HERE/assemble.py" "$WORK/microterm" "$WORK/tinyarm" "$OUT" "$WORK"
else
  python3 -B "$HERE/assemble.py" "$WORK/microterm" "$WORK/tinyarm" "$OUT"
fi

if [ -n "${EXPECT:-}" ]; then
  echo "==> compared with $EXPECT"
  python3 - "$OUT/files" "$EXPECT" <<'COMPARE'
import hashlib, json, sys
from pathlib import Path

files, expected = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text())["files"]
other = 0
for f in sorted(p for p in files.rglob("*") if p.is_file()):
    name = str(f.relative_to(files))
    same = expected.get(name, {}).get("sha256") == hashlib.sha256(f.read_bytes()).hexdigest()
    other += not same
    print("same     " if same else "DIFFERENT", name)
sys.exit(1 if other else 0)
COMPARE
fi
