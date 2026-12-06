'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');

// Exercise the actual startup and refresh handlers with delayed Keychain replies.
function setup(readPasswordQuietly,readPassword=()=>assert.fail('意外请求了交互式读取')){
  const binding={device_id:'synthetic-device',owner_id:'synthetic-owner',origin:'http://127.0.0.1:7777'};
  const state={bound:binding,origin:binding.origin,feed:{cursor:7,refs:[]}};
  const connections=[];
  const context=vm.createContext({process:{platform:'darwin'},storeFixture:{state,readPassword,readPasswordQuietly},connections,setTimeout,clearTimeout,
    __dirname:path.resolve(__dirname,'../src'),require(name){
      if(name==='electron')return {app:{requestSingleInstanceLock:()=>false,quit(){},on(){}}};
      if(name.startsWith('node:'))return require(name);
      return {};
    }});
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../src/main.cjs'),'utf8'),context);
  vm.runInContext('store=storeFixture; attach=(account,saved)=>connections.push({account,saved});',context);
  return {state,connections,run:code=>vm.runInContext(code,context)};
}
test('服务地址变化时停止恢复并保留原绑定',async()=>{
  let reads=0;const x=setup(()=>{reads++;return 'synthetic';});
  x.state.origin='https://other.invalid';
  await x.run('restoreBinding()');assert.equal(reads,0);assert.equal(x.connections.length,0);
  assert.equal(x.state.bound.origin,'http://127.0.0.1:7777');
});
test('访问被拒后刷新同一绑定；空凭据保留原记录',async()=>{
  const replies=[new Error('denied'),null,'synthetic'];
  const x=setup(async()=>{const v=replies.shift();if(v instanceof Error)throw v;return v;});
  const saved=x.state.feed,binding=x.state.bound;
  await x.run('restoreBinding()');assert.equal(x.run('data().retryBinding'),true);
  await x.run("command('refresh')");assert.equal(x.run('status'),'找不到设备凭据');
  assert.equal(x.state.bound,binding);assert.equal(x.state.feed,saved);assert.equal(x.connections.length,0);
  await x.run("command('refresh')");assert.equal(x.connections.length,1);
  assert.equal(x.connections[0].saved,saved);assert.equal(x.connections[0].account.device_id,binding.device_id);
});
test('等待期间合并读取并丢弃过时的授权结果',async()=>{
  let resolve,reads=0;
  const x=setup(()=>{reads++;return new Promise(r=>{resolve=r;});});
  const pending=x.run('restoreBinding()');assert.equal(x.run('restoreBinding()'),pending);
  await new Promise(setImmediate);assert.equal(reads,1);
  x.state.bound=null;resolve('synthetic');await pending;assert.equal(x.connections.length,0);
});
test('静默读取遇到锁定或 ACL 拒绝后，仅本人重连走交互读取',async()=>{
  let quietReads=0,interactiveReads=0;
  const x=setup(async()=>{quietReads++;throw Error('interaction not allowed');},async()=>{
    interactiveReads++;
    if(interactiveReads===1)throw Error('cancelled');
    return 'synthetic';
  });
  const binding=x.state.bound,saved=x.state.feed;
  await x.run('restoreBinding()');
  await x.run("command('refresh')");
  assert.equal(quietReads,2);assert.equal(interactiveReads,0);
  assert.equal(x.run('status'),'等待本人重新连接');
  await x.run("command('reconnect')");
  assert.equal(x.connections.length,0);assert.equal(x.state.bound,binding);assert.equal(x.state.feed,saved);
  await x.run("command('reconnect')");
  assert.equal(interactiveReads,2);assert.equal(x.connections[0].account.device_id,binding.device_id);
  assert.equal(x.connections[0].saved,saved);
});

test('后台请求被服务端拒绝时保留凭据和绑定',async()=>{
  const x=setup(()=>assert.fail());
  const original=x.state.bound;
  await x.run("feed={sync:async()=>{throw Object.assign(Error(),{status:401});},stop(){}};tick(feed)");
  assert.equal(x.state.bound,original);
  assert.equal(x.run('feed'),null);
  assert.equal(x.run('status'),'设备授权已失效');
});
