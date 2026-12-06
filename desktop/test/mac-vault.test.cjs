'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const vm = require('node:vm');
const {promisify} = require('node:util');

// Run the packaged store and its actual child script in JS contexts. Every boundary
// to Electron, child processes, the filesystem profile and Security is a test double.
function installed({guardFails=false, denied=false, missing=false}={}) {
  const src = path.resolve(__dirname,'../src');
  const reader = fs.readFileSync(path.join(__dirname,'../build/mac-vault-reader.cjs'),'utf8');
  const resources = '/fixture/AgentTogether.app/Contents/Resources';
  const executable = '/fixture/AgentTogether.app/Contents/MacOS/AgentTogether';
  const profile = '/fixture/profile';
  const binding = {origin:'http://127.0.0.1:8888',device_id:'fixture-device'};
  const account = crypto.createHash('sha256').update(profile).digest('hex').slice(0,24)+':'+binding.origin+':'+binding.device_id;
  const calls = [];

  function execFile() { assert.fail('真实子进程不得启动'); }
  execFile[promisify.custom] = async (exe,args,options) => {
    assert.equal(exe,executable);
    assert.equal(args[0],resources+'/mac-vault/mac-vault-reader.cjs');
    assert.equal(args[1],resources+'/app.asar.unpacked/node_modules/@napi-rs/keyring-darwin-arm64/keyring.darwin-arm64.node');
    assert.equal(options.env.ELECTRON_RUN_AS_NODE,'1');
    assert.equal(options.env.CFFIXED_USER_HOME,'/fixture');
    assert.equal(options.env.NODE_OPTIONS,undefined);
    let stdout='';
    const child={argv:[exe,...args],stdout:{write:b=>{stdout+=b.toString('utf8');}}};
    vm.runInNewContext(reader, {Buffer,process:child,require(name) {
      if(name==='./quiet-guard.node') {
        calls.push('disable-ui');
        if(guardFails)throw Error('guard unavailable');
        return {};
      }
      assert.equal(name,args[1]);
      return {Entry:class {
        constructor(service,key) {
          assert.equal(service,'AgentTogether Desktop');
          assert.equal(key,account);
        }
        getSecret() {
          calls.push('read');
          if(denied)throw Error('interaction not allowed');
          return missing ? null : Buffer.from('synthetic');
        }
      }};
    }});
    if(child.exitCode)throw Error('child exited');
    return {stdout};
  };

  const mod={exports:{}};
  vm.runInNewContext(fs.readFileSync(path.join(src,'store.cjs'),'utf8'), {
    module:mod,__dirname:src,
    process:{platform:'darwin',execPath:executable,resourcesPath:resources,env:{CFFIXED_USER_HOME:'/fixture',NODE_OPTIONS:'unused'}},
    require(name) {
      if(name==='electron')return {app:{isPackaged:true}};
      if(name==='node:child_process')return {execFile};
      if(name==='node:fs')return {mkdirSync(){},readFileSync(){return '{}';}};
      if(name==='@napi-rs/keyring')return {AsyncEntry:class {constructor(){calls.push('interactive');throw Error('unexpected reader');}}};
      if(['node:path','node:crypto','node:util'].includes(name))return require(name);
      throw Error('unexpected module');
    }
  });
  const store=mod.exports.openStore(profile);
  return {calls,read:()=>store.readPasswordQuietly(binding)};
}

test('安装版子进程以原身份和账户在禁交互后实际读取',async()=>{
  const x=installed();
  assert.equal(await x.read(),'synthetic');
  assert.deepEqual(x.calls,['disable-ui','read']);
});
test('禁止交互失败时，实际读取次数为零',async()=>{
  const x=installed({guardFails:true});
  await assert.rejects(x.read());assert.deepEqual(x.calls,['disable-ui']);
});
test('ACL 拒绝与条目不存在分别返回，均不升级交互',async()=>{
  const denied=installed({denied:true}),missing=installed({missing:true});
  await assert.rejects(denied.read());assert.equal(await missing.read(),null);
  for(const x of [denied,missing])assert.deepEqual(x.calls,['disable-ui','read']);
});
