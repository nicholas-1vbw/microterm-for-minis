import assert from 'node:assert/strict';
import vm from 'node:vm';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { join } from 'node:path';

const dir = process.argv[2] || '.';
const code = readFileSync(join(dir, 'provider.js'), 'utf8');
const list = JSON.parse(readFileSync(join(dir, 'files.json')));
const base = 'https://raw.githubusercontent.com/nicholas-1vbw/microterm-for-minis/enhanced';
const old = 'https://raw.githubusercontent.com/xwl2256-commits/microterm-for-minis/';
const mirror = 'https://mirror.example.net/assets';
const pack = 'microterm-enhanced';
assert.equal(list.manifest.id, pack);
assert.equal(list.manifest.version, '5cabe742dce51cd9fcb5af054f08d3041cb1a207');
assert(!code.includes('const CURRENT =') && !code.includes('const JS ='));
assert(!code.includes(list.files['tinyarm.wasm'].sha256));
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const version = Object.values(list.files).map(f => f.sha256.slice(0,8)).join('');
for (const [addr, expected] of [[base,base],[mirror,mirror],
  [old+'166b5712aab28ff9fdf99e2b963db01210205925/',base],
  [old+'3871d54d7c59d6bb6b0a94e163ef2df64da614fc',base]]) {
  let C, opens=0;
  const requests=[];
  const db = new Map([['installed','yes'],['brought',version],
    ['files',{...list, base:addr, by:'1.0.2'}]]);
  const host = {
    app:{osVersion:'27.3.1',platform:'ios'}, phone:{}, sleep:()=>new Promise(()=>{}),
    store:{get:k=>db.get(k),set:(k,v)=>db.set(k,v),delete:k=>db.delete(k)},
    fetch: async url=>{requests.push(url);return {ok:true,json:list};},
    browser:{open:async ({files})=>{
      for(const [name, meta] of Object.entries(list.files)) {
        const key=name==='tinyarm-jit.js'?'tinyarm-jit-host.js':name;
        assert.equal(files[key].url,expected+'/files/'+name);
        assert.equal(files[key].sha256,meta.sha256);
        assert.equal(digest(readFileSync(join(dir,'files',name))),meta.sha256);
      }
      if (!opens && expected===base) assert(files['place1/tinyarm.wasm'].url.startsWith('https://cdn.jsdelivr.net/gh/nicholas-1vbw/'));
      return {reused:false,messages:async()=>[],evaluate:async(c,a)=>{
        if(c==='resumes') return false;
        if(c==='JSON.stringify(mtClock)' || c==='JSON.stringify(rngReport())') return '{}';
        assert.equal(c,'start(arg)');assert.equal(a.manifest.id,pack);
        assert.equal(a.memoryMB,768);assert.equal(a.jitStep,0);
        assert.equal(a.build,list.files['tinyarm.wasm'].sha256.slice(0,16));
        if(!opens++) {
          for(const n of ['microterm-worker.js','tinyarm.wasm']) assert(a.bring.includes(n));
          assert(!a.bring.some(n=>n.startsWith('rootfs-')));
        } else assert.equal(a.bring.length,0);
        return {version:3};
      }};
    }}
  };
  const ctx=vm.createContext({host,console,ComputerProvider:class{},registerComputerProvider:c=>C=c});
  vm.runInContext(code,ctx);
  assert.equal(C.id,'local.minis.microterm-enhanced');
  assert.equal(C.fields.find(f=>f.key==='source').default,base);
  for(let i=0;i<2;i++) {
    const config={source:addr,memory:0.75,cores:4};
    const request={command:i?'mt-clock':'mt-rng'};
    for await (const msg of new C().exec(request,{config,signal:{aborted:false}})) {
      if(msg.exit!==undefined) assert.equal(msg.exit,0);
    }
  }
  assert.equal(opens,2);assert.deepEqual(requests,[expected+'/files.json']);
}
console.log('OK: Fork source, old defaults, custom mirror, disk, JS/Wasm URLs, checksum, warm cache');
