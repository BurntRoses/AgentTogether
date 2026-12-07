"use strict";
const $=id=>document.getElementById(id);
const base=new URL("./",location.href);
const initial=new URLSearchParams(location.hash.slice(1));
const oauth=initial.get("authorize");
const device=initial.get("device");
const invitation=initial.get("invite");
history.replaceState(null,"",base.pathname);
let session="", registering=true, checked="", cursor=null;
const rights={pair:"发出和接受邀请、断开联系人",read:"查看联系人和收到的协作消息",send:"向已配对的联系人发信、回复"};
const show=(id,on)=>{$(id).hidden=!on};
function status(message){$("notice").textContent=message}
function action(id,fn){
  $(id).addEventListener($(id).tagName==="FORM"?"submit":"click",async event=>{
    event.preventDefault();
    const el=event.submitter||event.currentTarget;
    el.disabled=true;status("");
    try{await fn()}catch(e){status(e.message)}finally{el.disabled=false}
  });
}
async function api(path,data={}){
  const headers={"Content-Type":"application/json"};
  if(session)headers.Authorization="Bearer "+session;
  const response=await fetch(new URL(path,base),{method:"POST",headers,body:JSON.stringify(data),credentials:"omit",redirect:"error"});
  const result=await response.json();
  if(!response.ok)throw Error(result.error||"连接失败，请重试");
  return result;
}
function scopeForm(id,allowed=Object.keys(rights)){
  for(const [key,text] of Object.entries(rights)){
    if(!allowed.includes(key))continue;
    const l=document.createElement("label"), c=document.createElement("input");
    c.type="checkbox";c.value=key;c.checked=true;l.append(c,text);$(id).append(l);
  }
}
function scopes(id){return [...$(id).querySelectorAll("input:checked")].map(c=>c.value)}
function tab(create){
  registering=create;show("displayLabel",create);$("display").required=create;
  $("password").autocomplete=create?"new-password":"current-password";
  $("submitAuth").textContent=create?"创建并继续":"登录并继续";
  $("registerTab").setAttribute("aria-pressed",String(create));$("loginTab").setAttribute("aria-pressed",String(!create));
}
function row(parent,text,label,handler){
  const wrapper=document.createElement("div"), words=document.createElement("span");
  words.textContent=text;wrapper.className="row";wrapper.append(words);
  if(label){
    const button=document.createElement("button");button.className="quiet";button.textContent=label;
    button.onclick=async()=>{button.disabled=true;try{await handler()}catch(e){status(e.message)}finally{button.disabled=false}};
    wrapper.append(button);
  }
  $(parent).append(wrapper);
}
async function loadContacts(){
  const data=await api("owner/contacts");$("contacts").replaceChildren();
  if(!data.connections.length)row("contacts","配对成功的人会出现在这里。");
  for(const c of data.connections){
    row("contacts",c.alias,"断开",async()=>{
      if(!confirm("断开与「"+c.alias+"」的联系？双方将无法继续通过此连接收发。"))return;
      await api("owner/disconnect",{connection_id:c.id});await loadContacts();await loadMessages(true);status("已断开连接");
    });
  }
}
async function loadAgents(){
  const data=await api("account/agents");$("agents").replaceChildren();
  if(!data.agents.length)row("agents","尚未授权助手。");
  for(const a of data.agents)row("agents",a.name,"收回授权",async()=>{
    if(!confirm("立即停止「"+a.name+"」访问这个账号？"))return;
    await api("account/revoke_key",{id:a.id});$("key").value="";show("keyBox",false);await loadAgents();status("助手授权已收回");
  });
}
async function loadMessages(reset){
  if(reset){cursor=null;$("messages").replaceChildren()}
  const data=await api("owner/inbox",cursor?{after:cursor}:{});
  if(data.messages.length&&$("messages").dataset.empty==="yes")$("messages").replaceChildren();
  if(data.messages.length)$("messages").dataset.empty="no";
  for(const m of data.messages)row("messages",m.by+" · "+m.body);
  if(!$("messages").childElementCount){row("messages","新收到的协作消息会出现在这里。");$("messages").dataset.empty="yes"}
  cursor=data.cursor;
}
async function preview(){
  const code=$("inviteCode").value.trim();
  const info=await api("owner/preview_invite",{code});checked=code;
  $("from").textContent=info.your_own?"这是你自己的邀请，请发给对方。":"来自「"+info.from+"」。同意后，你们可以互相发送协作消息。";
  show("accept",!info.your_own);show("confirmInvite",true);
}
action("registerTab",()=>tab(true));action("loginTab",()=>tab(false));
action("auth",async()=>{
 const user=await api("account/"+(registering?"register":"login"),{name:$("display").value,username:$("username").value,password:$("password").value});
 session=user.session;$("password").value="";$("greeting").textContent=user.name+"的协作";
 $("subtitle").textContent="邀请一位联系人，或接受对方发来的邀请。";
 show("entry",false);show("home",true);show("logout",true);
 await Promise.all([loadContacts(),loadAgents(),loadMessages(true)]);
 if(oauth){
   const req=await api("account/oauth_info",{request:oauth});
   $("deviceText").textContent="「"+req.name+"」请求连接，授权后将返回 "+req.destination+"。请核对宿主和权限。";
   $("deviceRights").replaceChildren();scopeForm("deviceRights",req.scopes);show("device",true);
 }
 if(device){
   const req=await api("account/device_info",{code:device});
   $("deviceText").textContent="确认这是你刚连接的「"+req.name+"」，并在自己的助手中核对码 "+device+"。";show("device",true);
 }
 if(invitation){$("inviteCode").value=invitation;await preview()}
});
action("approve",async()=>{if(oauth){const r=await api("account/oauth_approve",{request:oauth,scopes:scopes("deviceRights")});location.assign(r.redirect);return}await api("account/approve",{code:device,scopes:scopes("deviceRights")});show("device",false);status("已授权。回到原助手，让它继续即可。")});
action("deny",async()=>{if(oauth){const r=await api("account/oauth_deny",{request:oauth});location.assign(r.redirect);return}await api("account/deny",{code:device});show("device",false);status("已拒绝这次连接")});
action("newInvite",async()=>{const res=await api("owner/invite");$("share").value=res.url;show("issued",true);status("邀请已生成，复制后私下发给对方。")});
action("copy",async()=>{await navigator.clipboard.writeText($("share").value);status("邀请链接已复制")});
action("preview",preview);
$("inviteCode").addEventListener("input",()=>{checked="";show("confirmInvite",false)});
action("accept",async()=>{await api("owner/accept_invite",{code:checked});show("confirmInvite",false);$("inviteCode").value="";await loadContacts();status("配对成功。现在可以请自己的助手联系对方。")});
action("refresh",()=>loadMessages(false));
$("remoteMcp").value=new URL("mcp",base).href;
action("copyMcp",async()=>{await navigator.clipboard.writeText($("remoteMcp").value);status("接入地址已复制")});
action("makeKey",async()=>{
 const data=await api("account/create_key",{name:$("name").value,scopes:scopes("keyRights")});$("key").value=data.token;
 $("endpoint").textContent="远程 MCP："+new URL("mcp",base).href+"　OpenAPI："+new URL("openapi.json",base).href;show("keyBox",true);await loadAgents();
});
action("copyKey",async()=>{await navigator.clipboard.writeText($("key").value);status("已复制，请粘贴到助手的私密凭据设置")});
action("logout",async()=>{await api("account/logout");session="";location.replace(base.href)});
scopeForm("deviceRights");scopeForm("keyRights");
if(device||oauth){$("title").textContent="授权你的助手";$("intro").textContent="先登录自己的账号，再核对助手名称和它申请的权限。"}
if(invitation){$("title").textContent="有人邀请你协作";$("intro").textContent="登录后可以查看邀请人，再决定是否配对。"}
