'use strict';
const {spawn}=require('node:child_process');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {createInterface}=require('node:readline');
const {randomUUID}=require('node:crypto');
async function fixture({origin,dir}={}){
  dir ||= fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()),'AgentTogether-桌面-'));
  let server;
  if(!origin) {
    server=spawn(process.env.PYTHON || 'python3',['-B',path.resolve(__dirname,'../../server.py'),'--port','0','--db',path.join(dir,'test.sqlite')],{stdio:['ignore','pipe','inherit']});
    origin=await new Promise((resolve,reject)=>{server.once('error',reject);server.once('exit',()=>reject(new Error('broker 已退出')));createInterface({input:server.stdout}).once('line',s=>resolve(s.split(' ')[1]));});
  }
  async function call(url,{body,headers={},method}={}) {const r=await fetch(origin+'/api/'+url,{method:method || (body?'POST':'GET'),headers:{'Content-Type':'application/json',...headers},body:body&&JSON.stringify(body)});if(!r.ok)throw new Error(`${url.split('?')[0]} ${r.status}`);return {data:await r.json(),cookie:r.headers.get('set-cookie')?.split(';')[0]};}
  async function person(name){const login={username:randomUUID(),password:randomUUID()};const reg=await call('register',{body:{name,...login}});const owner=(url,body,method)=>call(url,{headers:{Cookie:reg.cookie},body,method}).then(r=>r.data);const token=(await owner('agent',{name:name+'助手'})).token;const agent=(url,body)=>call(url,{headers:{Authorization:'Bearer '+token},body}).then(r=>r.data);return {owner,agent,login};}
  const a=await person('桌面验收'),b=await person('协作验收');
  const inv=await a.agent('connections/invites',{alias:'协作者'});await b.agent('connections/accept',{code:inv.code,alias:'发起方'});
  const link=await a.agent('connections/resolve?alias='+encodeURIComponent('协作者'));
  const task=()=>a.agent('tasks',{connection_id:link.id,expected_recipient_id:link.peer_id,client_id:randomUUID(),title:'核对样本清单',description:'复核合成样本',constraints:'只使用合成记录',acceptance_criteria:'提供明细'});
  async function approval(){
    await b.owner('relay/native/credential',{name:'协作验收助手'});
    const actor=await a.owner('relay/native/credential',{name:'桌面验收助手'});
    const r=await call('native/collaborate',{headers:{Authorization:'Bearer '+actor.token},body:{target:'协作者',kind:'ask',purpose:'复核样本授权',content:'可以核对合成样本吗？',key:randomUUID()}});
    return r.data;
  }
  return {dir,origin,a,b,task,approval,close:async()=>{if(server){const ended=new Promise(r=>server.once('exit',r));server.kill();await ended;}fs.rmSync(dir,{recursive:true,force:true});}};
}
module.exports={fixture};
