#!/usr/bin/env python3
"""Check an already-built Enhanced dist and add CI metadata, not a second installer."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
stage = Path(sys.argv[1]).resolve()
if stage != root/'dist' or not (stage/'files.json').is_file():
    raise SystemExit('Pass the dist directory after scripts/build.py check')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(name, value):
    (stage/name).write_text(json.dumps(value, indent=2) + '\n')


results = []
for test in ('provider.mjs', 'port.mjs', 'update.mjs', 'fork-source.mjs', 'host-rng.mjs', 'resume-gate.mjs',
             'clock.cjs', 'clock-smp.cjs', 'poll-oneoff.cjs', 'opfs-discard.cjs', 's16.mjs', 'balloon.mjs', 'idle.mjs'):
    args = [stage] if test in ('s16.mjs', 'fork-source.mjs', 'host-rng.mjs', 'opfs-discard.cjs') else [stage/'provider.js'] if test.endswith('.mjs') else []
    subprocess.run(['node', root/'tests'/test, *args], cwd=stage, check=True)
    results.append({'test': test, 'result': 'pass'})
write('test-report.json', {'tests': results, 'device_tested_by_ci': False})
write('build-info.json', {
    'revision': subprocess.check_output(['git','rev-parse','HEAD'], cwd=root, text=True).strip(),
    'wasm_sha256': sha(stage/'files/tinyarm.wasm'), 'provider_sha256': sha(stage/'provider.js'),
    'resource_count': len(json.loads((stage/'files.json').read_bytes())['files']),
    'pinned_inputs': json.loads((root/'upstream.lock').read_bytes()),
})
shutil.copyfile(root/'LICENSE', stage/'LICENSE')
for name in ['licenses','sources']:
    shutil.copytree(root/name, stage/name, dirs_exist_ok=True)
checks = stage/'SHA256SUMS'
checks.write_text(''.join(f'{sha(p)}  {p.relative_to(stage)}\n' for p in sorted(stage.rglob('*'))
                          if p.is_file() and p != checks))
