const test=require('node:test'),assert=require('node:assert/strict');
const {fixture}=require('./broker.cjs');const {Feed,DeviceAPI}=require('../src/device.cjs');
test('隔离真实服务：配对、事件、重启、已读、撤销',async t=>{
 const x=await fixture();t.after(x.close);const api=new DeviceAPI(x.origin);const pair=await x.a.owner('devices/pair',{name:'桌面验收',platform:'macos'});const account=await api.redeem(pair.code);await assert.rejects(api.redeem(pair.code));
 let saved;let changes=[];const build=()=>new Feed(api,account,saved,v=>{saved=v;},(_,c)=>changes.push(...c));let f=build();await f.sync();await x.task();await f.sync();assert.equal(changes.length,1);const e=changes[0];assert.match(e.route,/^\/#task\//);f.stop();f=build();await f.sync();assert.equal(changes.length,1);
 await api.read(account,e.cursor);await f.sync();assert.equal(saved.refs[0].read,true);assert.equal(saved.refs[0].cursor,e.cursor);assert.equal(changes.length,1);assert.ok(saved.cursor>e.cursor);
 await x.a.owner('devices/'+account.device_id,null,'DELETE');await assert.rejects(f.sync(),{status:401});
});
