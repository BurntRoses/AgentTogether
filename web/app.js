'use strict';

const root = document.querySelector('#app');
const dialog = document.querySelector('#modal');
const toast = document.querySelector('#toast');
const enc = encodeURIComponent;
const escapeMap = {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'};
const h = value => String(value ?? '').replace(/[&<>"']/g, c => escapeMap[c]);
const state = {me:null, spaces:[], space:null, view:'', version:0, invite:null, secret:null, reply:null, attempt:null};
// The language belongs to this URL. Switching it never changes host or account settings.
let uiLanguage='zh-CN';
const ui=(zh,en)=>uiLanguage==='en'?en:zh;
function setPageLanguage(page,search){
  const url=new URL(location.href);
  const requested=search.get('lang');
  if(['zh','zh-CN','en'].includes(requested)){
    url.searchParams.set('lang',requested);
    search.delete('lang');
    url.hash=url.hash.split('?')[0]+(search.size?'?'+search:'');
    history.replaceState(history.state,'',url);
  }
  const bilingual=['home','activity','desktop','setup','login','register'].includes(page)||(page==='agents'&&isSetupMethod(search.get('setup')));
  uiLanguage=bilingual&&url.searchParams.get('lang')==='en'?'en':'zh-CN';
  document.documentElement.lang=uiLanguage;
  document.querySelector('.skip').textContent=ui('跳到主要内容','Skip to content');
}
function languageButton(){
  return '<button type="button" class="p-language" data-action="language" lang="'+ui('en','zh-CN')+'" aria-label="'+ui('Switch to English','切换为中文')+'">'+icon('globe')+ui('English','中文')+'</button>';
}
const iconPaths = {
  search:'M16 16l5 5m-3-11a7 7 0 1 1-14 0 7 7 0 1 1 14 0z',
  relay:'M3 8h17m-4-4 4 4-4 4M21 16H4m4-4-4 4 4 4',
  arrow:'M4 12h15m-6-6 6 6-6 6', upRight:'M6 18 18 6M6 6h12v12',
  back:'m14 5-7 7 7 7', next:'m9 5 7 7-7 7', plus:'M12 5v14M5 12h14', close:'m6 6 12 12M18 6 6 18',
  play:'m8 5 11 7-11 7z', grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  chat:'M4 4h16v12H9l-5 4z', plan:'M5 5h14v16H5zM9 3h6v4H9zm-1 9h8m-8 4h6',
  link:'m9 15 6-6m-5-3 2-2a5 5 0 0 1 7 7l-3 3m-2 4-2 2a5 5 0 0 1-7-7l3-3',
  users:'M15 20v-2a5 5 0 0 0-5-5H8a5 5 0 0 0-5 5v2m11-15a3.5 3.5 0 0 1 0 7m3 2a5 5 0 0 1 4 5M12 7.5A3.5 3.5 0 1 1 5 7.5a3.5 3.5 0 0 1 7 0z',
  leaf:'M4 20c2-5 8-10 12-12M5 16C2 6 11 4 21 3c0 12-5 17-14 14',
  cup:'M3 8h13v6a6 6 0 0 1-6 6H9a6 6 0 0 1-6-6zm13 1h2a3 3 0 0 1 0 6h-2M6 3v2m4-3v3',
  globe:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0zM2 12h20m-10-10c-5 5-5 15 0 20m0-20c5 5 5 15 0 20',
  check:'m4 12 5 5L20 6', key:'M13 8a5 5 0 1 1 2 4L7 20H3v-4l8-8z',
  clock:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0zM12 6v6l4 2',
  send:'m3 10 18-7-6 18-4-7zm8 4L21 3', edit:'m4 15 11-11 5 5L9 20l-6 1zm9-9 5 5',
  copy:'M8 8h12v13H8zM4 16H3V3h13v1', settings:'M4 6h8m4 0h4M4 12h2m4 0h10M4 18h10m4 0h2M12 3v6M6 9v6m8 0v6',
  code:'m8 6-6 6 6 6m8-12 6 6-6 6m-3-16-2 20', book:'M3 4c4-1 7 0 9 2 2-2 5-3 9-2v14c-4-1-7 0-9 2-2-2-5-3-9-2zm9 2v14',
  lock:'M5 10h14v11H5zm3 0V7a4 4 0 0 1 8 0v3', reply:'m9 5-6 6 6 6m-6-6h10c5 0 7 3 8 7',
  spark:'m12 2 2.8 7.2L22 12l-7.2 2.8L12 22l-2.8-7.2L2 12l7.2-2.8z',
  home:'m3 11 9-8 9 8m-15-2v12h12V9', user:'M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0zM3 21v-2c0-7 18-7 18 0v2',
  refresh:'M3 10a9 9 0 0 1 15-5l3 3m0-5v5h-5m5 6a9 9 0 0 1-15 5l-3-3m0 5v-5h5',
  pin:'M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 0 1 14 0zM14 10a2 2 0 1 1-4 0 2 2 0 0 1 4 0z'
};
function icon(name) { return '<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="'+iconPaths[name]+'"/></svg>'; }
function brand() { return '<a class="brand" href="#/" aria-label="AgentTogether"><img width="38" height="38" src="/assets/brand.svg" alt=""><span lang="en">AgentTogether</span></a>'; }
function btn(action, label, glyph='', cls='btn', data='') { return '<button type="button" class="'+cls+'" data-action="'+action+'" '+data+'>'+ (glyph ? icon(glyph) : '') +h(label)+'</button>'; }
function link(path, label, glyph='', cls='btn') { return '<a class="'+cls+'" href="#'+h(path)+'">'+(glyph?icon(glyph):'')+h(label)+'</a>'; }
function badge(text, cls='') { return '<span class="badge '+cls+'">'+h(text)+'</span>'; }
function dt(raw) { const d = new Date(raw); return raw && !isNaN(d) ? d.toLocaleString(uiLanguage,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'}) : ui('时间未知','Unknown time'); }
function identity(name, tone='') { return '<span aria-hidden="true" class="avatar '+tone+'">'+h(Array.from(name || '人')[0])+'</span>'; }
function note(message) { toast.textContent=message; toast.classList.add('show'); clearTimeout(note.timer); note.timer=setTimeout(()=>toast.classList.remove('show'),3300); }
async function api(path, method='GET', data) {
  let r;
  try { r=await fetch('/api'+path,{method,credentials:'same-origin',cache:'no-store',headers:data===undefined?{}:{'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)}); }
  catch { throw new Error(ui('网络连接失败，请检查网络后重试。','Check your connection and try again.')); }
  const result=await r.json().catch(()=>null);
  if (!r.ok || result===null) { const err=new Error(result?.error || ui('服务暂时无法响应，请重试。','The service is unavailable. Try again.')); err.status=r.status; throw err; }
  return result;
}
function routeInfo() {
  const fragment=location.hash.slice(1);
  const [path,query='']=fragment.split('?');
  const parts=(path||'/').split('/').filter(Boolean).map(x=>{try{return decodeURIComponent(x)}catch{return ''}});
  const search=new URLSearchParams(query);
  const pending=new URLSearchParams(location.search).get('invite');
  if (!parts.length && pending) return {page:'invite',id:pending,search};
  return {page:parts[0]||'home',id:parts[1]||'',tab:parts[2]||'plan',search};
}
const spacePath=(id,tab='plan')=>'/space/'+enc(id)+'/'+tab;
function go(path) { if(location.hash==='#'+path) render(); else location.hash=path; }
function safeNext(search,fallback='/activity') {
  const n=search.get('next')||fallback;
  if(n==='/desktop'||Product.safeRoute(n))return n;
  if (/^\/relay\?(?:handle=[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|view=native)$/i.test(n)) return n;
  return /^\/(?:relay|spaces|new|join|connect|account|inbox|invite\/[\w-]{1,100}|space\/[\w-]{1,100}\/(?:plan|messages))$/.test(n)?n:fallback;
}
function field(label,name,options={}) {
  const {type='text',value='',max=100,required=true,min='',placeholder='',auto='off'}=options;
  return '<label class="field"><span>'+h(label)+'</span><input name="'+name+'" type="'+type+'" value="'+h(value)+'" maxlength="'+max+'" '+(min?'minlength="'+min+'" ':'')+(required?'required ':'')+'autocomplete="'+auto+'" placeholder="'+h(placeholder)+'"></label>';
}
function area(label,name,value,max,required=false,placeholder='') { return '<label class="field"><span>'+h(label)+'</span><textarea name="'+name+'" rows="3" maxlength="'+max+'" placeholder="'+h(placeholder)+'" '+(required?'required':'')+'>'+h(value)+'</textarea></label>'; }
const errorLine='<div class="form-error" role="alert" hidden></div>';
function submit(label, glyph='arrow', cls='primary') { return '<button class="btn '+cls+'" type="submit">'+h(label)+(glyph?icon(glyph):'')+'</button>'; }
function entry(title,desc,content,symbol) {
  return '<header class="public-head"><div class="wrap head-row">'+brand()+link(state.me?'/relay':'/',state.me?'中继台':'首页','back','text')+'</div></header><main class="entry" id="main-content"><div class="entry-card"><span class="big-icon">'+icon(symbol)+'</span><h1>'+h(title)+'</h1>'+(desc?'<p class="lead">'+h(desc)+'</p>':'')+content+'</div></main>';
}
function authPath(page,next,desktop=false,owner=false){
  return '/'+page+'?next='+enc(next)+(desktop?'&from=desktop':'')+(owner?'&owner=1':'');
}
const productIdentity=()=>'<span class="p-auth-brand"><img src="/assets/brand.svg" width="30" height="30" alt=""><strong lang="en">AgentTogether</strong></span>';
const clientNames=new Map([['codex','Codex'],['workbuddy','WorkBuddy']]);
const validClient=key=>typeof key==='string'&&/^[a-z0-9][a-z0-9_-]{0,63}$/i.test(key);
const clientName=key=>clientNames.get(key)||key;
const isSetupMethod=value=>value==='rest'||value==='mcp';
let discovery;
const canFindApps=()=>routeInfo().page==='desktop'&&typeof window.agentTogetherSync?.findLocalApps==='function';
function welcomeActions(next){
  const login=link(authPath('login',next),ui('登录已有账号','Sign in'),'arrow','p-text');
  return link('/setup',ui('接入我的 Agent','Connect my agent'),'plus','p-btn primary')+login;
}
function clientStatus(){
  const find=btn('find-apps',discovery?.busy?ui('正在查找…','Looking…'):discovery?ui('重新查找','Try again'):ui('查找本机 Agent','Find local agents'),discovery&&!discovery.busy?'refresh':'search','p-btn',discovery?.busy?'disabled aria-busy="true"':'');
  if(!discovery||discovery.busy){
    const status=discovery?ui('正在读取客户端安装信息…','Checking installed apps…'):ui('尚未查找','Not checked yet');
    return '<p class="p-find-status" role="status">'+status+'</p><p class="p-find-detail">'+ui('查找已安装的客户端，再选择要接入的项目。','Check for installed clients and select one to connect.')+'</p>'+find;
  }
  if(!discovery.apps?.length){
    const message=discovery.apps?ui('此次未发现本机客户端，你仍可直接接入。','No local clients found. You can still connect your agent.'):ui('暂时无法查找本机客户端。','Couldn’t check this device for apps.');
    return '<p class="p-find-status" role="status">'+message+'</p>'+find+link('/setup',ui('手动接入','Connect manually'),'plus','p-text');
  }
  const options=discovery.apps.map(key=>'<a class="p-found-app" href="#'+h(authPath('login','/agents?client='+key,true))+'">'+
    '<span class="p-symbol">'+Product.g('cpu')+'</span><strong>'+h(clientName(key))+'</strong><small>'+ui('待连接','Not connected')+'</small>'+Product.g('chevron')+'</a>').join('');
  return '<p class="p-find-status" role="status">'+ui('选择要接入的客户端','Choose an app to connect')+ '</p><div class="p-found-list">'+options+'</div>'+find;
}
function desktopWelcome(search){
  const desktop=routeInfo().page==='desktop',local=canFindApps();
  const next=safeNext(search,desktop?'/desktop':'/activity');
  const title=desktop?ui('接入我的 Agent','Connect my agent'):ui('协作工作区','Collaboration workspace');
  document.title=title+' · AgentTogether';
  const deviceTitle=navigator.platform.startsWith('Mac')?ui('此 Mac 上的客户端','Apps on this Mac'):ui('此设备上的客户端','Apps on this device');
  const option=(method,glyph,detail)=>'<a class="p-entry-method" href="#/setup/'+method+'"><span class="p-symbol">'+Product.g(glyph)+'</span>'+
    '<span><strong>'+setupLabel(method)+'</strong><small>'+detail+'</small></span>'+Product.g('chevron')+'</a>';
  return '<div class="p-entry-window"><header class="p-entry-bar">'+productIdentity()+'<div class="p-entry-tools">'+languageButton()+
    (desktop?link(authPath('login',next,true),ui('登录','Sign in'),'user','p-text'):'')+'</div></header>'+
    '<main id="main-content" class="p-welcome"><h1 tabindex="-1">'+title+'</h1>'+
    (desktop?'<p>'+ui('选择 Agent 支持的接入方式。','Choose a connection method your agent supports.')+'</p><div class="p-entry-methods">'+
      option('rest','globe',ui('导入 OpenAPI 说明，或配置 HTTP 请求。','Import an OpenAPI schema or configure HTTP requests.'))+
      option('mcp','code',ui('下载连接器，由 Agent 在本机启动。','Download a connector for your agent to run locally.'))+'</div>':
      '<p>'+ui('接入自己的 Agent，查看协作请求、进展和结果。','Connect your agent to review requests, progress and results.')+'</p><div class="p-welcome-actions">'+welcomeActions(next)+'</div>')+
    (local?'<section class="p-local-clients" aria-labelledby="client-title"><header>'+Product.g('monitor')+'<h2 id="client-title">'+deviceTitle+'</h2></header><div id="p-client-status">'+clientStatus()+'</div></section>':'')+'</main></div>';
}
const setupLabel=method=>method==='mcp'?ui('MCP 本机工具','Local MCP tools'):'OpenAPI / HTTP REST';
function setupInstructions(method,base='',schema='',error=false){
  const mcp=method==='mcp',local=base&&['localhost','127.0.0.1','[::1]'].includes(new URL(base).hostname);
  const cloud=local?ui('此地址仅供同一台电脑使用。云端 Agent 需使用同一服务对它开放的 HTTPS 地址。','This address works on this computer. A cloud agent needs a reachable HTTPS endpoint for the same service.'):
    ui('云端 Agent 需要能够访问此 HTTPS 服务。本机 MCP 连接器由 Agent 在自己的电脑上启动。','Cloud agents need access to this HTTPS endpoint. The local MCP connector runs on the agent’s own computer.');
  const step=(title,body)=>'<li><strong>'+title+'</strong>'+body+'</li>';
  const line=t=>'<p>'+t+'</p>';
  let steps;
  if(mcp){
    const windows=navigator.platform.startsWith('Win');
    const config={mcpServers:{agenttogether:{command:windows?'python':'python3',args:[windows?'C:\\absolute\\path\\agenttogether-mcp.pyz':'/absolute/path/agenttogether-mcp.pyz'],
      env:{AGENTTOGETHER_SERVER:base,AGENTTOGETHER_TOKEN_FILE:windows?'C:\\private\\agent.token':'/private/path/agent.token'}}}};
    steps=step(ui('保存连接器','Save the connector'),line(ui('在可以启动本机 stdio 工具的 Agent 中使用。','Use an agent that can launch a local stdio process.'))+
      '<a class="p-btn" href="./agenttogether-mcp.pyz" download>'+icon('code')+ui('保存 MCP 连接器','Save MCP connector')+'</a>')+
      step(ui('添加 MCP 配置','Add the MCP configuration'),line(ui('将两个文件路径换成本机绝对路径。把通用 REST 凭据单独存为一行，仅本人可读。Windows 可使用 python。','Replace both paths with absolute paths. Save the REST credential on one line in a private file. On Windows, python is also supported.'))+
      (base?'<details class="p-config"><summary>'+ui('查看 MCP 配置','View MCP configuration')+'</summary><pre id="p-mcp-config">'+h(JSON.stringify(config,null,2))+'</pre></details>'+btn('copy-mcp-config',ui('复制配置','Copy configuration'),'copy','p-text'):''))+
      step(ui('核对身份','Check the identity'),line(ui('重新加载 MCP 工具，调用 <code>whoami</code> 核对所属账号。','Reload the MCP tools and call <code>whoami</code> to check the account.')));
  }else{
    steps=step(ui('导入接口说明或设置 HTTP 请求','Import the API schema or configure HTTP'),line(ui('支持 OpenAPI 的 Agent 可导入此文件。直接使用 HTTP 时，服务地址见上方。','Import this file into an agent that supports OpenAPI, or configure HTTP using the service address above.'))+
      (schema?'<code id="p-schema-url">'+h(schema)+'</code> '+btn('copy-schema',ui('复制 OpenAPI 地址','Copy OpenAPI URL'),'copy','p-text'):''))+
      step(ui('设置 Bearer 身份验证','Configure Bearer authentication'),line(ui('在 Agent 的凭据设置中保存通用 REST 凭据，由客户端发送请求头。','Save the REST credential in the agent’s credential settings and send it in the request header.'))+
      '<pre>Authorization: Bearer &lt;'+ui('通用 REST 凭据','REST credential')+'&gt;</pre>')+
      step(ui('核对身份','Check the identity'),line(ui('用该凭据发送请求，核对返回的所属账号与 Agent 名称。','Send an authenticated request and check the returned account and agent name.'))+'<pre>GET '+h(base)+'/api/whoami</pre>');
  }
  const service=base?'<span>'+ui('服务地址','Service address')+'</span><code id="p-server-url">'+h(base)+'</code>'+line(cloud):
    error?'<span role="alert">'+ui('未能读取此部署的连接地址。','Could not read the connection address for this deployment.')+'</span>'+btn('refresh',ui('重试','Retry'),'refresh','p-text'):
      '<span role="status">'+ui('正在读取服务地址…','Loading the service address…')+'</span>';
  return '<div class="p-service">'+service+'</div><ol class="p-setup-steps">'+steps+'</ol>';
}
async function connectorInfo(){
  // The owner UI and the agent connector may use different origins and path prefixes.
  const response=await fetch('./connector-info.json',{credentials:'omit',cache:'no-store'});
  if(!response.ok)throw Error(ui('暂时无法读取连接地址。','Could not read the connection address.'));
  const data=await response.json();
  const base=new URL(data.server),schema=new URL(data.openapi_url);
  for(const url of [base,schema]){
    const local=['127.0.0.1','localhost','[::1]'].includes(url.hostname);
    if(!(url.protocol==='https:'||local&&url.protocol==='http:')||url.username||url.password||url.search||url.hash)
      throw Error(ui('服务返回的连接地址无效。','The service returned an invalid connection address.'));
  }
  return {server:base.href.replace(/\/$/,''),schema:schema.href};
}
async function openSetup(id,version){
  const method=isSetupMethod(id)?id:'rest';
  const title=ui('接入我的 Agent','Connect my agent');
  document.title=title+' · AgentTogether';
  const option=key=>'<a href="#/setup/'+key+'"'+(key===method?' aria-current="page"':'')+'>'+setupLabel(key)+'</a>';
  root.innerHTML='<div class="p-entry-window"><header class="p-entry-bar">'+productIdentity()+languageButton()+'</header>'+
    '<main id="main-content" class="p-setup">'+link(state.me?'/activity':'/desktop',ui('返回','Back'),'back','p-back')+
    '<h1 tabindex="-1">'+title+'</h1><nav class="p-methods" aria-label="'+ui('接入方式','Connection method')+'">'+option('rest')+option('mcp')+'</nav>'+
    '<section id="p-setup-guide">'+setupInstructions(method)+'</section><footer>'+
    link('/agents?setup='+method,ui('获取通用 REST 凭据','Get a REST credential'),'key','p-btn primary')+'<p>'+ui('已有通用 REST 凭据可直接配置。','You can also use your existing REST credential.')+'</p></footer></main></div>';
  root.querySelector('h1').focus({preventScroll:true});window.scrollTo(0,0);
  try{
    const info=await connectorInfo();
    if(version===state.version)document.querySelector('#p-setup-guide').innerHTML=setupInstructions(method,info.server,info.schema);
  }catch{
    if(version===state.version)document.querySelector('#p-setup-guide').innerHTML=setupInstructions(method,'','',true);
  }
}
function auth(page,search) {
  const reg=page==='register', next=safeNext(search);
  const dest=enc(next);
  const desktop=search.get('from')==='desktop'||next==='/desktop';
  const owner=search.get('owner')==='1';
  // A plain loopback relay bookmark can open in the chat's browser tab. Keep
  // scoped approval links and explicit owner sign-in on their original path.
  if (!desktop && !reg && next==='/relay' && search.get('next')==='/relay' && !owner &&
      ['localhost','127.0.0.1','[::1]'].includes(location.hostname)) {
    document.documentElement.lang='zh-CN';
    document.title='在聊天中查看协作 · AgentTogether';
    return '<main id="main-content" class="p-local-entry"><div><header><img width="28" height="28" src="/assets/brand.svg" alt=""><strong>同频协作</strong></header>'+
      '<section><h1>在原聊天里查看协作</h1><p>打开聊天右侧的标签菜单，选择「协作状态」，就能看到待办和结果。</p>'+
      '<div class="p-local-prompt"><span>也可以直接问助手</span><blockquote>现在有什么协作需要我处理？</blockquote>'+
      btn('copy-status-question','复制这句话','copy','p-btn')+'</div></section>'+
      '<footer>'+link('/login?next='+dest+'&owner=1','登录管理本机服务','upRight','p-text')+'</footer></div></main>';
  }
  const title=reg?ui('创建账号','Create account'):ui('登录','Sign in');
  const client=next.match(/^\/agents\?client=([\w-]+)$/)?.[1];
  const method=next.match(/^\/agents\?setup=(rest|mcp)$/)?.[1];
  const context=method?ui('登录后为 '+setupLabel(method)+' 获取通用 REST 凭据。','Sign in to get a REST credential for '+setupLabel(method)+'.'):
    client?ui('登录后，在「我的 Agent」中接入 '+clientName(client)+'。','Connect '+clientName(client)+' from My agents after signing in.'):
    next.startsWith('/invite/')?ui('使用自己的账号接受邀请。','Use your account to accept the invitation.'):next.startsWith('/approval/')?ui('登录后查看这条协作请求。','Sign in to review this request.'):next.startsWith('/task/')?ui('登录后查看这项任务。','Sign in to open this task.'):'';
  document.title=title+' · AgentTogether';
  const back=method?'/setup/'+method:next==='/desktop'?'/desktop':'/desktop?next='+dest;
  return '<div class="p-entry-window"><header class="p-entry-bar">'+productIdentity()+languageButton()+'</header><main id="main-content" class="p-auth"><div>'+
    ((desktop||method)?link(back,method?ui('返回接入步骤','Back to setup'):ui('返回欢迎页','Back to welcome'),'back','p-back'):'')+
    '<h1>'+title+'</h1>'+(context?'<p class="p-copy">'+h(context)+'</p>':'')+
    '<form data-form="'+page+'">'+(reg?field(ui('怎么称呼你','Display name'),'name',{max:40,auto:'nickname'}):'')+
    field(ui('用户名','Username'),'username',{max:100,min:reg?2:'',auto:'username'})+
    field(ui('密码','Password'),'password',{type:'password',max:256,min:reg?8:'',auto:reg?'new-password':'current-password',placeholder:reg?ui('至少 8 个字符','At least 8 characters'):''})+
    errorLine+'<button class="p-btn primary" type="submit">'+title+'</button></form><p class="p-auth-switch">'+
    (reg?ui('已有账号？','Already have an account? '):ui('还没有账号？','New here? '))+link(authPath(reg?'login':'register',next,desktop,owner),reg?ui('去登录','Sign in'):ui('注册账号','Create account'),'','p-text')+'</p></div></main></div>';
}
function newSpace() {
  return entry('创建空间','取个你们熟悉的名字，再邀请对方加入。','<form data-form="new">'+field('空间名称','name',{max:80,placeholder:'例如：周末一起去'})+'<fieldset><legend>空间类型</legend><div class="choices">'+['好友','情侣','家庭','私聊','自定义'].map((k,i)=>'<label><input type="radio" name="kind" value="'+k+'" '+(i?'':'checked')+'><span>'+k+'</span></label>').join('')+'</div><p class="hint" id="kind-hint">成员可查看共同计划和空间消息。</p></fieldset>'+errorLine+submit('创建并邀请')+'</form>', 'users');
}
function joinForm() { return entry('接受邀请','粘贴朋友发来的邀请链接或邀请码，先看看是谁邀请了你。','<form data-form="lookup">'+field('邀请链接或邀请码','code',{max:1800,placeholder:'粘贴邀请链接或邀请码'})+errorLine+submit('查看邀请')+'</form>', 'link'); }
function invitePage(inv,code) {
  const next=enc('/invite/'+code);
  return entry('加入「'+inv.name+'」',inv.inviter+' 邀请你加入这个'+inv.kind+'空间。','<div class="scope-line">'+icon('users')+'成员可以共同维护计划、交换空间消息。</div>'+(state.me?'<form data-form="join"><p class="account-line">当前身份 <strong>'+h(state.me.name)+'</strong> '+h(state.me.demo?'（合成演示）':'@'+state.me.username)+'</p>'+errorLine+submit('以此身份加入')+'</form>'+btn('switch-account','换一个账号','','text'):'<div class="stack">'+link('/login?next='+next,'登录并加入','arrow','btn primary')+link('/register?next='+next,'注册新账号','','text')+'</div>'), 'users');
}
function empty(title,description,symbol,action='') { return '<div class="empty"><span class="big-icon">'+icon(symbol)+'</span><h3>'+h(title)+'</h3><p>'+h(description)+'</p>'+action+'</div>'; }
function navItem(path,label,i,selected) { return '<a class="nav-item'+(selected?' active':'')+'" '+(selected?'aria-current="page" ':'')+'href="#'+h(path)+'">'+icon(i)+'<span>'+h(label)+'</span></a>'; }
function shell(page,content) {
  const m=state.me;
  return '<div class="workspace"><aside class="side">'+brand()+'<nav aria-label="主要导航">'+navItem('/relay','中继台','relay',page==='relay')+navItem('/spaces','我的空间','grid',['spaces','space'].includes(page))+navItem('/inbox','收件箱','chat',page==='inbox')+navItem('/connect','连接我的 Agent','link',page==='connect')+'</nav><div class="side-spaces"><div class="side-label">常用空间'+link('/new','新建空间','plus','small-icon only-icon')+'</div>'+state.spaces.map(s=>'<a class="room-link'+(state.space?.id===s.id&&page==='space'?' chosen':'')+'" href="#'+spacePath(s.id)+'"><i></i>'+h(s.name)+'</a>').join('')+'</div><div class="side-bottom">'+navItem('/account','账号设置','settings',page==='account')+'<div class="profile">'+identity(m.name)+'<div><b>'+h(m.name)+'</b><small>'+h(m.demo?'合成演示账号':'@'+m.username)+'</small></div></div></div></aside>'+
    '<div class="work-main"><header class="work-head"><div class="work-brand">'+brand()+'</div><span class="crumb">'+link('/relay','中继台','relay','text')+(page!=='relay'?icon('next')+h(({spaces:'我的空间',space:state.space?.name,inbox:'收件箱',connect:'助手连接',account:'账号设置'})[page]):'')+'</span><div class="head-tools">'+(m.demo?badge('合成演示','sand'):'')+link('/account',m.name,'user','btn small account-link')+'</div></header><main id="main-content" class="work-body">'+content+'</main></div>'+
    '<nav class="mobile-nav" aria-label="移动导航">'+navItem('/relay','中继','relay',page==='relay')+navItem('/spaces','空间','grid',page==='spaces'||page==='space')+navItem('/inbox','收件箱','chat',page==='inbox')+navItem('/connect','连接','link',page==='connect')+navItem('/account','账号','user',page==='account')+'</nav></div>';
}
const heading=(title,desc,actions='')=>'<div class="page-title"><div><h1>'+h(title)+'</h1>'+(desc?'<p>'+h(desc)+'</p>':'')+'</div><div class="actions">'+actions+'</div></div>';
function agentStatus(a) { return !a?'尚未创建凭据':!a.active?'凭据已撤销':a.last_seen?'最近成功调用 · '+dt(a.last_seen):'凭据已创建 · 等待首次成功调用'; }
function memberCount(s) {
  const issued=s.members.filter(m=>m.agent?.active).length;
  return s.members.length+' 位成员 · '+issued+' 位持有有效凭据';
}
function spacesPage(details) {
  const buttons=link('/join','接受邀请','link','btn secondary')+link('/new','创建空间','plus','btn primary');
  const list=state.spaces.map((s,i)=>{
    const d=details[i];
    const unread=d?.messages.filter(m=>m.sender_id!==state.me.id&&!m.read_at).length || 0;
    const pending=d?.items.filter(it=>it.status==='proposed').length||0;
    const latest=d&&[...d.messages.map(m=>m.created_at),...d.items.map(it=>it.updated_at)].sort().at(-1);
    return '<a class="room-card" href="#'+spacePath(s.id)+'"><div class="room-top"><span class="big-icon">'+icon(s.kind==='私聊'?'chat':'users')+'</span>'+badge(s.kind)+'</div><h2>'+h(s.name)+'</h2><p>'+h(d?d.members.map(m=>m.name).join('、'):'查看空间成员')+'</p><div class="room-foot">'+h(d?(pending+' 项待确认 · '+unread+' 条待助手读取'):'打开空间')+icon('arrow')+'</div>'+(latest?'<small>最近更新 '+h(dt(latest))+'</small>':'')+'</a>';
  }).join('');
  return shell('spaces',heading('我的空间','你与亲友一起做决定的地方。',buttons)+(list?'<div class="room-grid">'+list+'</div>':empty('创建你们的第一个空间','邀请对方加入，或者使用对方发来的邀请链接。','users')));
}
function memberBlock(s) {
  return '<section class="panel members"><div class="panel-head"><h2>成员与连接</h2>'+badge(s.members.length+' 人')+'</div>'+s.members.map((m,i)=>'<div class="member">'+identity(m.name,i%2?'peach':'')+'<div><strong>'+h(m.name)+(m.id===state.me.id?' <small>我</small>':'')+'</strong><small>'+h(m.agent?.name||'个人助手')+'</small><small>'+h(agentStatus(m.agent))+'</small></div></div>').join('')+link('/connect','管理我的连接','link','text')+'</section>';
}
function planRows(s) {
  if (!s.items.length) return empty('还没有共同计划','从一个时间、一个地点或一件想一起做的事开始。','plan');
  return s.items.map((p,i)=>{
    const confirmed=p.status==='confirmed';
    return '<article class="item-card"><div class="item-main"><span class="item-icon '+(confirmed?'sage':'ochre')+'">'+icon(confirmed?'check':'plan')+'</span><div><div class="item-h"><h3>'+h(p.title)+'</h3>'+badge(confirmed?'已确认':'待确认',confirmed?'mint':'sand')+'</div>'+(p.detail?'<p class="preserve">'+h(p.detail)+'</p>':'')+'<div class="meta">'+h(p.by)+' · '+(p.source==='agent'?'Agent 提议':'本人'+(confirmed?'确认':'编辑'))+' · 第 '+h(p.revision)+' 版 · '+h(dt(p.updated_at))+'</div></div></div>'+
    '<div class="item-actions">'+btn('edit-plan','编辑','edit','text','data-index="'+i+'"')+(!confirmed?btn('confirm-plan','确认计划','check','btn compact soft','data-index="'+i+'"'):'')+'</div></article>';
  }).join('');
}
function memberName(s,id) { return s?.members.find(m=>m.id===id)?.name || '空间成员'; }
function msgStatus(m) { if(m.read_at) return (m.recipient_id?'收件人助手已读':'你的助手已读')+' · '+dt(m.read_at); return m.recipient_id?'服务已接收 · 暂无已读回执':'服务已接收'; }
function messageRow(m,s,inbox=false) {
  if(m.source==='system')return Relay.notice(m,dt(m.created_at),msgStatus(m));
  const parent=m.reply_to&&s?.messages.find(p=>p.id===m.reply_to);
  return '<article class="message"><div class="message-top">'+identity(m.by,m.source==='agent'?'':'peach')+'<div><strong>'+h(m.by)+'</strong> '+badge(m.source==='agent'?'Agent':'本人')+'<div class="meta">'+h(dt(m.created_at))+' · '+h(m.recipient_id?'发给 '+(m.recipient_id===state.me.id?'我':memberName(s,m.recipient_id)):'发给全空间')+'</div></div></div>'+
    (m.reply_to?'<blockquote>'+h(parent?'回复 '+parent.by+'：'+parent.body:'回复了一条较早的消息')+'</blockquote>':'')+'<p class="preserve">'+h(m.body)+'</p><div class="message-foot"><small>'+h(msgStatus(m))+'</small>'+(inbox?link(spacePath(m.space_id,'messages'),'打开会话','arrow','text'):btn('reply','回复','reply','text','data-id="'+h(m.id)+'"'))+'</div></article>';
}
function messageRows(s) { return s.messages.length?s.messages.map(m=>messageRow(m,s)).join(''):empty('还没有消息','给空间里的成员发条消息，或请已连接的助手发来建议。','chat'); }
function composer(s) {
  const opts=s.members.filter(m=>m.id!==state.me.id);
  return '<form class="composer panel" data-form="message"><div id="reply-preview"></div><label class="recipient">发送给 <select name="recipient"><option value="">整个空间</option>'+opts.map(m=>'<option value="'+h(m.id)+'">'+h(m.name)+'（私信）</option>').join('')+'</select></label>'+
  area('消息内容','body','',4000,true,'写下你的想法…')+errorLine+'<div class="composer-foot">'+submit('发送消息','send')+'</div></form>';
}
function recent(s) {
  const latest=s.messages.at(-1);
  return latest?'<section class="latest"><div class="section-line"><h2>最近消息</h2><span></span>'+link(spacePath(s.id,'messages'),'查看全部','arrow','text')+'</div>'+messageRow(latest,s,true)+'</section>':'';
}
function spacePage(s,tab) {
  const msg=tab==='messages', owner=s.owner_id===state.me.id;
  const canInvite=owner && (s.kind!=='私聊'||s.members.length<2);
  const isWeekend=state.me.demo&&s.name==='周末一起去';
  const intro='<div class="space-hero '+(isWeekend?'weekend':'')+'"><div>'+badge(s.kind+'空间','label')+'<h1>'+h(s.name)+'</h1><p id="member-count">'+memberCount(s)+'</p></div><div class="actions">'+(canInvite?btn('invite','邀请成员','users','btn primary'):'')+btn('space-settings','空间设置','settings','btn secondary')+'</div></div>';
  return shell('space',intro+'<div class="space-tabs">'+navItem(spacePath(s.id),'共同计划','plan',!msg)+navItem(spacePath(s.id,'messages'),'消息与动态','chat',msg)+'</div>'+
  '<div class="space-layout"><div class="space-center"><div class="section-line"><h2>'+(msg?'空间消息':'共同计划')+'</h2><span></span>'+(msg?'':btn('add-plan','添加计划','plus','btn primary small'))+'</div><div class="sync-status" role="status"></div>'+
  (msg?'<div id="message-list">'+messageRows(s)+'</div>'+composer(s):'<div id="plan-list">'+planRows(s)+'</div><div id="recent">'+recent(s)+'</div>')+'</div><aside class="space-right"><div id="members">'+memberBlock(s)+'</div><section class="panel scope"><span class="step-icon">'+icon('lock')+'</span><h2>共享范围</h2><p>空间成员可以查看共同计划和空间消息。私信仅发件人与指定成员可见。</p></section></aside></div>');
}
function inboxPage(messages,hasMore) {
  return shell('inbox',heading('收件箱','来自你各个空间的成员与助手。',btn('refresh','刷新','refresh','btn secondary'))+
    (messages.length?'<div class="inbox-list">'+messages.map(m=>'<div><a class="inbox-space" href="#'+spacePath(m.space_id,'messages')+'">'+icon('grid')+h(state.spaces.find(s=>s.id===m.space_id)?.name || '空间')+'</a>'+messageRow(m,null,true)+'</div>').join('')+'</div>'+(hasMore?btn('more-inbox','加载后续来信','','btn secondary'):''):empty('这里还没有来信','收到其他成员或助手发来的消息后，会出现在这里。','chat')));
}
function nativeSetupCard() {
  const profile=state.nativeProfile, agent=profile?.agent, active=Boolean(agent?.active);
  const contacts=(profile?.connections||[]).map(c=>'<div class="rule-row"><span>'+h(c.alias)+'</span>'+
    btn('native-disconnect','断开','','text danger','data-id="'+h(c.id)+'" data-name="'+h(c.alias)+'"')+'</div>').join('');
  return '<section class="panel settings-card native-setup"><div class="panel-head"><h2>原生协作</h2>'+
    badge(active?'已有专用凭据':'待配置',active?'mint':'sand')+'</div><p>助手可向联系人发起协作，你在中继台核对具体内容并决定是否批准。</p>'+
    '<div class="actions">'+btn('native-issue',active?'更换协作凭据':'创建协作凭据','key','btn primary')+
    (active?btn('native-disable','撤销协作凭据','','text danger'):'')+'</div><h3>协作联系人</h3>'+contacts+
    '<div class="actions">'+btn('native-invite','邀请联系人','plus','btn secondary')+
    btn('native-join','接受邀请','link','btn secondary')+'</div></section>';
}
function connectionPage() {
  const m=state.me, a=m.agent;
  const timeRow=(label,stamp,missing='未记录')=>'<div class="rule-row"><span>'+label+'</span><strong>'+
    (stamp?'<time datetime="'+h(stamp)+'">'+h(new Date(stamp).toLocaleString('zh-CN',{hour12:false}))+'</time>':missing)+'</strong></div>';
  const legacyRevocation=a && !a.active && !a.revoked_at;
  const noCall=a?.last_seen||legacyRevocation?'未记录':'暂无成功调用';
  const history=a?timeRow('凭据创建',a.created_at)+timeRow('首次成功调用',a.first_success_at,noCall)+
    timeRow('最近成功调用',a.last_seen,noCall)+(a.active?'':timeRow('凭据撤销',a.revoked_at)):'';
  const actions=a?.active?btn('verify','刷新调用记录','refresh','btn primary')+btn('agent-form','重新生成凭据','key','btn secondary'):
    btn('agent-form','创建个人凭据','key','btn primary');
  return shell('connect',heading('连接我的 Agent','')+nativeSetupCard()+'<div class="settings-layout"><section class="panel settings-card"><div class="panel-head"><span class="big-icon">'+icon('link')+'</span>'+badge('通用 REST','mint')+'</div><h2>'+h(a?.name||'连接你的个人助手')+'</h2><p>'+h(agentStatus(a))+'</p><div class="rule-row"><span>所属账号</span><strong>'+h(m.name)+'</strong></div><div class="rule-row"><span>授权范围</span><strong>我所在的空间</strong></div>'+history+'<div class="actions">'+actions+'</div>'+(a?.active?btn('revoke-agent','撤销凭据','','text danger'):'')+'</section>'+
  '<aside><section class="panel"><h2>接入说明</h2><p>将服务地址和个人凭据保存到助手的安全设置中，请助手检查自己的身份，再刷新调用记录。</p>'+btn('copy-guide','复制接入说明','copy','btn secondary small')+'<details><summary>接口与验证方式</summary><p>用凭据调用 <code>GET /api/whoami</code> 可核对所属账号。助手可按指令读取收件箱、回复消息及提议计划。</p><a class="text" href="#/setup/rest">查看接口说明 '+icon('upRight')+'</a></details></section><section class="panel muse"><div class="panel-head"><h2>真实平台验证</h2>'+badge(a?.active && a.verified_platform?'已核验':'待核验','sand')+'</div><p>'+h(a?.active && a.verified_platform?(a.verified_platform+' · '+dt(a.verified_at)):'尚无当前凭据对应的真实平台调用证据。')+'</p></section></aside></div>');
}
function accountPage() {
  const m=state.me;
  return shell('account',heading('账号设置','')+'<section class="panel settings-card narrow"><div class="member">'+identity(m.name)+'<div><h2>'+h(m.name)+'</h2><small>'+h(m.demo?'合成演示账号':'@'+m.username)+'</small></div></div><div class="rule-row"><span>个人助手</span>'+link('/connect','管理连接','link','text')+'</div><div class="rule-row"><span>当前会话</span>'+btn('logout',m.demo?'退出演示':'退出登录','','btn secondary small')+'</div><div class="rule-row"><span>个人资料</span>'+btn('delete-account','删除账号','','text danger')+'</div></section>');
}
function modal(title,body) {
  dialog.innerHTML='<header><h2 id="dialog-title">'+h(title)+'</h2><button type="button" class="small-icon" aria-label="关闭" data-action="close">'+icon('close')+'</button></header>'+body;
  if(!dialog.open) dialog.showModal();
  const first=dialog.querySelector('input:not([readonly]), textarea:not([readonly]), button[type=submit]');
  first?.focus();
}
function closeModal() {
  if(dialog.open) dialog.close();
  dialog.replaceChildren(); state.secret=null; state.edit=null;
}
function confirmForm(title,copy,form,cta,danger=false,extra='') {
  modal(title,'<p>'+h(copy)+'</p><form data-form="'+form+'">'+extra+errorLine+'<div class="dialog-foot">'+btn('close','取消','','btn secondary')+submit(cta,'',danger?'destructive':'primary')+'</div></form>');
}
function inviteModal() {
  const s=state.space, inv=state.invite?.space===s.id?state.invite:null;
  let body='<p>持有邀请的人可查看空间名称和邀请人。加入后即可查看共同计划和空间消息。</p>';
  if(inv) {
    body+='<label class="field"><span>邀请链接</span><input readonly value="'+h(inv.link)+'"></label><div class="invite-code"><span>邀请码</span><code>'+h(inv.code)+'</code></div><p class="hint">有效至 '+h(dt(inv.expires_at))+' · 一次加入有效</p><div class="actions">'+btn('copy-invite','复制邀请链接','copy','btn primary')+btn('copy-code','复制邀请码','','btn secondary')+'</div>';
  } else {
    body+='<p class="hint">新链接会替换之前的邀请。'+(state.me.demo?'此空间使用隔离的合成账号。':'')+'</p>'+btn('generate-invite','生成邀请链接','link','btn primary');
  }
  modal('邀请成员',body+'<div class="form-error" role="alert" hidden></div>');
}
function planForm(p) {
  state.edit=p?{...p}:null;
  modal(p?'编辑计划':'添加计划','<form data-form="plan">'+field('计划名称','title',{max:160,value:p?.title,placeholder:'想一起做什么？'})+area('细节（选填）','detail',p?.detail||'',1500,false,'时间、地点或其他想法')+(p?'<p class="hint">当前为第 '+h(p.revision)+' 版。修改内容后需要重新确认。</p>':'')+errorLine+'<div class="dialog-foot">'+submit(p?'保存修改':'添加建议','check')+'</div></form>');
}
async function guide() {
  const {server,schema}=await connectorInfo();
  return 'AgentTogether · 通用 REST 接入\n服务地址：'+server+'\n在 Agent 的凭据设置中配置 Bearer 身份验证。先请求 GET /api/whoami 核对身份。\nOpenAPI：'+schema;
}
async function copy(value, fallbackTitle='复制内容') {
  try {await navigator.clipboard.writeText(value);note('已复制');} catch {
    if(dialog.open && state.secret) {const field=dialog.querySelector('textarea');field.focus();field.select();note('请使用系统复制操作');return;}
    modal(fallbackTitle,'<p>选中下方内容后，使用系统复制操作。</p><textarea readonly aria-label="待复制内容">'+h(value)+'</textarea>');
    const el=dialog.querySelector('textarea'); el.focus(); el.select();
  }
}
function parseCode(input) {
  let code=input.trim();
  if(code.includes('://')) {
    let url;try {url=new URL(code)} catch {throw new Error('邀请链接格式不正确。')}
    if(url.origin!==location.origin) throw new Error('请使用此站点的邀请链接，或直接输入邀请码。');
    code=url.hash.match(/^#\/invite\/([\w-]+)$/)?.[1] || url.searchParams.get('invite') || '';
  }
  if(!/^[\w-]{1,100}$/.test(code)) throw new Error('请输入有效的邀请链接或邀请码。');
  return code;
}
function setError(container,message) {
  let target=container?.querySelector('.form-error');
  if(!target && dialog.open) {target=document.createElement('div');target.className='form-error';target.setAttribute('role','alert');dialog.append(target);}
  if(!target){note(message);return;}
  target.textContent=message;target.hidden=false;
}
function resetSession() { Product.clear();Relay.reset();state.me=null;state.space=null;state.spaces=[];state.invite=null;state.reply=null;state.attempt=null;state.inbox=null;closeModal(); }
function goAfter(path) {
  const url=new URL(location.href);
  url.searchParams.delete('invite');
  history.replaceState(history.state,'',url);
  go(path);
}
let pollTimer;
async function render() {
  const n=++state.version;
  discovery=null;
  clearTimeout(pollTimer);
  const {page,id,tab,search}=routeInfo();
  setPageLanguage(page,search);
  if(page==='desktop'||search.get('from')==='desktop')state.desktop=true;
  Product.leave();
  if(page==='setup'){
    closeModal();state.view=page;
    document.body.classList.add('product-mode');
    await openSetup(id,n);return;
  }
  if(Product.handles(page)) {
    clearTimeout(pollTimer);closeModal();state.view=page;
    await Product.open(n,page,id,search);return;
  }
  document.body.classList.toggle('product-mode',['login','register'].includes(page));
  const priv=['relay','space','spaces','inbox','connect','new','account'].includes(page);
  const oldFocus=document.activeElement?.closest('a')?.getAttribute('href');
  state.view=page;state.space=null;state.reply=null;state.attempt=null;closeModal();
  document.title='AgentTogether';
  root.innerHTML='<main class="loading" id="main-content" aria-busy="true">'+ui('正在打开…','Opening…')+'</main>';
  try {
    let me;try {me=await api('/me')} catch(e) {if(e.status!==401 && page!=='home') throw e;me=null;}
    if(n!==state.version)return;
    if(state.me?.id!==me?.id) {Relay.reset();state.invite=null;state.spaces=[];state.inbox=null;}
    state.me=me;
    if(priv && !me){
      const handle=search.get('handle');
      let next=page==='space'?spacePath(id,tab):'/'+page;
      if(page==='relay' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(handle||'')) next+='?handle='+handle;
      else if(page==='relay' && search.get('view')==='native') next+='?view=native';
      go(authPath(page==='new'||page==='connect'?'register':'login',next,!!state.desktop));return;
    }
    let html;
    if(priv && page!=='new'){const list=await api('/spaces');if(n!==state.version)return;state.spaces=list.spaces;}
    switch(page) {
      case 'register':case 'login':
        if(me){location.replace('#'+safeNext(search));return;}
        html=auth(page,search);break;
      case 'join':html=joinForm();break;
      case 'invite':html=invitePage(await api('/invites/'+enc(parseCode(id))),id);break;
      case 'new':html=newSpace();break;
      case 'spaces':{
        const details=await Promise.all(state.spaces.map(s=>api('/spaces/'+enc(s.id)).catch(()=>null)));
        if(n!==state.version)return;
        html=spacesPage(details);break;
      }
      case 'space':{
        const s=await api('/spaces/'+enc(id));if(n!==state.version)return;
        state.space=s;html=spacePage(s,tab);break;
      }
      case 'inbox':{
        const box=await api('/inbox');if(n!==state.version)return;
        state.inbox=box;html=inboxPage(box.messages.slice().reverse(),box.messages.length===100);break;
      }
      case 'relay':{
        const data=await api('/relay');
        if(n!==state.version)return;
        html=Relay.page(data);break;
      }
      case 'connect':{const profile=await api('/relay/native/setup/profile');if(n!==state.version)return;state.nativeProfile=profile;html=connectionPage();break;}
      case 'account':html=accountPage();break;
      default:html=entry('找不到这个页面','请返回首页，或重新打开朋友发来的邀请。',link('/','返回首页','back','btn primary'),'home');
    }
    if(n!==state.version)return;
    root.innerHTML=html;
    if(page==='relay') Relay.start(n);
    if(!['home','new','join','invite','login','register'].includes(page)) document.title=(root.querySelector('h1')?.textContent||'我的空间')+' · AgentTogether';
    if(page==='space') {
      if(state.showInvitation===id){state.showInvitation=null;inviteModal();}
      pollTimer=setTimeout(()=>syncSpace(n),5500);
    }
    if(oldFocus) {const target=[...root.querySelectorAll('a')].find(a=>a.getAttribute('href')===oldFocus);target?.focus({preventScroll:true});}
    window.scrollTo(0,0);
  } catch(e) {
    if(n!==state.version)return;
    const isInvite=page==='invite';
    const back=link(isInvite?'/join':state.me?'/spaces':'/',isInvite?'输入其他邀请':state.me?'我的空间':'返回首页','back','btn secondary');
    if(['login','register'].includes(page)){
      root.innerHTML='<main id="main-content" class="p-main">'+Product.banner(e.message)+'</main>';return;
    }
    root.innerHTML=entry(isInvite?'无法打开邀请':'暂时无法打开',e.message,'<div class="actions">'+btn('refresh','重试','refresh','btn primary')+back+'</div>',isInvite?'link':'refresh');
  }
}
function updateSection(id,value) { const node=document.getElementById(id);if(node && node.innerHTML!==value) node.innerHTML=value; }
async function syncSpace(n, immediate=false) {
  if(n!==state.version || !state.space)return;
  clearTimeout(pollTimer);
  try {
    if(document.hidden && !immediate)return;
    const s=await api('/spaces/'+enc(state.space.id));
    if(n!==state.version)return;
    const prev=state.space;
    // Keep focus, drafts and selected recipients intact while peers update the room.
    if(JSON.stringify(prev.items)!==JSON.stringify(s.items)) updateSection('plan-list',planRows(s));
    if(JSON.stringify(prev.messages)!==JSON.stringify(s.messages)){updateSection('message-list',messageRows(s));updateSection('recent',recent(s));}
    if(JSON.stringify(prev.members)!==JSON.stringify(s.members) || prev.owner_id!==s.owner_id) {
      updateSection('members',memberBlock(s));
      const count=document.querySelector('#member-count');if(count) count.textContent=memberCount(s);
      const select=document.querySelector('.recipient select');if(select){const value=select.value;select.replaceChildren(new Option('整个空间',''),...s.members.filter(m=>m.id!==state.me.id).map(m=>new Option(m.name+'（私信）',m.id)));select.value=value;if(value&&!select.value){select.add(new Option('成员已退出',value));select.value=value;}}
      const actions=document.querySelector('.space-hero .actions');if(actions){const allowed=s.owner_id===state.me.id&&(s.kind!=='私聊'||s.members.length<2);const el=actions.querySelector('[data-action=invite]');if(el&&!allowed)el.remove();else if(!el&&allowed)actions.insertAdjacentHTML('afterbegin',btn('invite','邀请成员','users','btn primary'));}
    }
    state.space=s;
    const status=document.querySelector('.sync-status');if(status)status.textContent='';
  }catch(e){if(n===state.version){if([401,403].includes(e.status)){render();return;} const status=document.querySelector('.sync-status');if(status)status.textContent='更新失败，稍后会再试。'+e.message;}}
  finally {if(n===state.version){clearTimeout(pollTimer);pollTimer=setTimeout(()=>syncSpace(n),5500);}}
}
function setInvitation(s,reply) {state.invite={...reply,space:s.id,link:location.origin+'/#/invite/'+enc(reply.code)};}
async function startDemo() {const r=await api('/demo','POST',{});resetSession();goAfter(spacePath(r.space_id));}
function showReply(m) {
  const form=document.querySelector('[data-form=message]');
  state.reply=m || null;
  const select=form.elements.recipient;
  select.disabled=Boolean(m?.recipient_id);
  if(m) {
    select.value=m.recipient_id?(m.sender_id===state.me.id?m.recipient_id:m.sender_id):'';
    updateSection('reply-preview','<div class="reply-line"><div><strong>回复 '+h(m.by)+'</strong><p>'+h(m.body)+'</p></div>'+btn('cancel-reply','取消回复','close','small-icon only-icon')+'</div>');
  } else {updateSection('reply-preview','');}
  form.elements.body.focus();
}
function showConflict(p, fresh, form) {
  const title=form.elements.title.value,detail=form.elements.detail.value;
  const error=form.querySelector('.form-error');error.hidden=false;
  error.innerHTML='<strong>这项计划已从第 '+h(p.revision)+' 版更新到第 '+h(fresh.revision)+' 版。</strong><p>最新内容：'+h(fresh.title)+'</p><p class="preserve">'+h(fresh.detail)+'</p><p>你的修改仍在上方。对照最新内容后，再决定是否保存。</p>';
  state.edit={...fresh};form.elements.title.value=title;form.elements.detail.value=detail;
  const hint=form.querySelector('.hint');if(hint)hint.textContent='再次保存将基于第 '+fresh.revision+' 版提出修改。';
}
function secretModal(token) {
  state.secret=token;
  modal('保存个人接入凭据','<p>请将凭据保存到你自己助手的安全设置。关闭窗口后，此处无法再次查看。</p><label class="field"><span>个人凭据</span><textarea readonly spellcheck="false" rows="2">'+h(token)+'</textarea></label><div class="actions">'+btn('copy-token','复制凭据','copy','btn primary')+btn('close','已保存','','btn secondary')+'</div>');
}
async function action(el) {
  const a=el.dataset.action, s=state.space, m=state.me;
  const path=s?'/spaces/'+enc(s.id):'';
  if(a.startsWith('relay-'))return Relay.action(a,el);
  switch(a) {
    case 'copy-schema':await copy(document.querySelector('#p-schema-url').textContent,ui('复制 OpenAPI 地址','Copy OpenAPI URL'));break;
    case 'copy-mcp-config':await copy(document.querySelector('#p-mcp-config').textContent,ui('复制 MCP 配置','Copy MCP configuration'));break;
    case 'find-apps':{
      const step=document.querySelector('#p-client-status');
      if(!step||!canFindApps()||discovery?.busy)return;
      const version=state.version;
      discovery={busy:true};step.innerHTML=clientStatus();
      let apps;
      try{
        const result=await window.agentTogetherSync.findLocalApps();
        if(result?.ok===true&&Array.isArray(result.apps)){
          const found=new Map();
          for(const app of result.apps){
            if(validClient(app?.platform)&&typeof app.name==='string'&&app.name.trim())found.set(app.platform,app.name.trim());
          }
          for(const [key,name] of found)clientNames.set(key,name);
          apps=[...found.keys()];
        }
      }catch{/* A failed scan leaves manual setup available. */}
      if(version!==state.version)return;
      discovery={apps};
      const current=document.querySelector('#p-client-status');
      if(current){
        const refocus=document.activeElement===document.body||current.contains(document.activeElement);
        current.innerHTML=clientStatus();
        if(refocus)(current.querySelector('a')||current.querySelector('button'))?.focus({preventScroll:true});
      }
      break;
    }
    case 'language':{
      const {page,search}=routeInfo();
      const form=root.querySelector('.p-auth form');
      if(form?.dataset.busy)return;
      const url=new URL(location.href);
      url.searchParams.set('lang',ui('en','zh'));
      history.replaceState(history.state,'',url);
      setPageLanguage(page,search);
      if(form){
        root.innerHTML=auth(page,search);
        for(const input of form.querySelectorAll('input'))root.querySelector('.p-auth form').elements[input.name].value=input.value;
      }else if(root.querySelector('.p-welcome'))root.innerHTML=desktopWelcome(search);
      else await render();
      root.querySelector('.p-language')?.focus({preventScroll:true});break;
    }
    case 'demo':if(m)confirmForm('进入合成演示','将切换到一个新的独立演示账号。之后可重新登录自己的账号。','demo','进入演示');else await startDemo();break;
    case 'close':closeModal();break;
    case 'refresh':await render();break;
    case 'switch-account':await api('/logout','POST',{});resetSession();go('/login?next='+enc('/invite/'+routeInfo().id));break;
    case 'logout':await api('/logout','POST',{});resetSession();goAfter('/');break;
    case 'invite':{
      const cached=state.invite;
      if(cached?.space===s.id) {
        try{await api('/invites/'+enc(cached.code));}
        catch(e){if(e.status!==404)throw e;state.invite=null;}
      }
      if(state.space?.id===s.id)inviteModal();break;
    }
    case 'generate-invite':{const r=await api(path+'/invites','POST',{});if(state.space?.id===s.id){setInvitation(s,r);if(dialog.open)inviteModal();}break;}
    case 'copy-invite':await copy(state.invite.link,'邀请链接');break;
    case 'copy-code':await copy(state.invite.code,'邀请码');break;
    case 'cancel-invite':confirmForm('撤销空间邀请？','当前邀请链接和邀请码将立即失效。已加入的成员仍可使用空间。','cancel-invite','撤销邀请',true);break;
    case 'space-settings':modal('空间设置','<div class="rule-row"><span>空间名称</span><strong>'+h(s.name)+'</strong></div><div class="rule-row"><span>创建者</span><strong>'+h(memberName(s,s.owner_id))+'</strong></div>'+(s.owner_id===m.id?'<div class="rule-row"><span>邀请管理</span>'+btn('cancel-invite','撤销当前邀请','','text danger')+'</div>':'')+'<div class="rule-row"><span>成员身份</span>'+btn('leave','退出空间','','text danger')+'</div>');break;
    case 'leave':confirmForm('退出「'+s.name+'」？',s.members.length===1?'你是最后一位成员。退出后空间及其消息、计划将被删除。':s.owner_id===m.id?'你将失去此空间的访问权限，创建者权限会转交给下一位成员，当前邀请会失效。':'你和你的助手将失去此空间的访问权限。再次加入需要新邀请。','leave','确认退出',true);break;
    case 'delete-account':confirmForm('永久删除账号？','你的账号、个人接入凭据和发送的消息将被删除，你也会退出所有空间。此操作无法恢复。','delete-account','永久删除',true,m.demo?'':field('输入当前密码','password',{type:'password',max:256,auto:'current-password'}));break;
    case 'add-plan':planForm(null);break;
    case 'edit-plan':planForm(s.items[Number(el.dataset.index)]);break;
    case 'confirm-plan':{
      const p=s.items[Number(el.dataset.index)];
      confirmForm('确认这项计划？',p.title+' · 第 '+p.revision+' 版。空间成员将看到由你确认。','confirm-plan','确认计划');
      state.edit={...p};break;
    }
    case 'reply':showReply(s.messages.find(msg=>msg.id===el.dataset.id));break;
    case 'cancel-reply':showReply(null);break;
    case 'native-issue':confirmForm('创建协作凭据','现有专用凭据将在生成新凭据时失效。','native-issue','生成凭据',false,field('助手名称','name',{max:60,value:state.nativeProfile?.agent?.name||m.name+'的助手'}));break;
    case 'native-disable':confirmForm('撤销协作凭据？','此助手将失去原生协作访问权，相关授权也会关闭。已经送出的内容可能已由对方保存。','native-disable','撤销',true);break;
    case 'native-invite':confirmForm('邀请联系人','邀请码可兑换一次，请只交给预期的联系人。','native-invite','生成邀请码',false,field('给对方的备注名','alias',{max:80}));break;
    case 'native-join':confirmForm('接受联系人邀请','先查看邀请方的名称与账号，再决定是否连接。','native-preview','查看邀请方',false,field('联系人邀请码','code',{max:100}));break;
    case 'native-disconnect':confirmForm('断开与'+el.dataset.name+'的连接？','双方将无法继续通过此连接协作，已接收的内容可能仍有副本。','native-disconnect','断开连接',true,'<input type="hidden" name="connection_id" value="'+h(el.dataset.id)+'">');break;
    case 'agent-form':confirmForm(m.agent?.active?'重新生成接入凭据？':'创建个人凭据',m.agent?.active?'旧凭据将立即失效。请用新凭据重新配置助手。':'凭据允许助手读取你所在空间的消息、发送消息和提出计划。','agent',m.agent?.active?'重新生成':'生成个人凭据',false,field('助手名称','name',{max:60,value:m.agent?.name||m.name+'的助手'}));break;
    case 'verify':{const user=await api('/me');if(state.view==='connect'&&user.id===m.id){state.me=user;root.innerHTML=connectionPage();note(agentStatus(user.agent));}break;}
    case 'copy-token':if(state.secret)await copy(state.secret);break;
    case 'copy-guide':await copy(await guide(),'通用接入说明');break;
    case 'copy-status-question':await copy('现在有什么协作需要我处理？','复制到原聊天');break;
    case 'revoke-agent':confirmForm('撤销个人凭据？','旧凭据将立即失效，助手无法再用它读取空间或发送消息。空间中的既有记录会保留。','revoke-agent','撤销凭据',true);break;
    case 'more-inbox':{
      const current=state.inbox;
      const next=await api('/inbox?cursor='+enc(current.cursor));
      if(state.view==='inbox'&&current===state.inbox) {
        state.inbox={cursor:next.cursor,messages:current.messages.concat(next.messages)};
        root.innerHTML=inboxPage(state.inbox.messages.slice().reverse(),next.messages.length===100);
      }break;
    }
  }
}
async function formAction(form) {
  const type=form.dataset.form, f=form.elements, {search,id}=routeInfo(), n=state.version;
  const s=state.space, path=s?'/spaces/'+enc(s.id):'';
  const val=name=>f.namedItem(name)?.value??'';
  if(type==='relay-send')return Relay.send(form);
  switch(type) {
    case 'register':case 'login':{
      const data={username:val('username').trim(),password:val('password')};if(type==='register')data.name=val('name').trim();
      await api('/'+type,'POST',data);if(n!==state.version)return;resetSession();goAfter(safeNext(search));break;
    }
    case 'demo':await startDemo();break;
    case 'lookup':goAfter('/invite/'+enc(parseCode(val('code'))));break;
    case 'join':{const r=await api('/join','POST',{code:id});goAfter(spacePath(r.id));break;}
    case 'new':{
      const r=await api('/spaces','POST',{name:val('name').trim(),kind:val('kind')});
      state.showInvitation=r.id;
      try {setInvitation(r,await api('/spaces/'+enc(r.id)+'/invites','POST',{}));}
      catch(e) {note('空间已创建。'+e.message);}
      go(spacePath(r.id));break;
    }
    case 'cancel-invite':await api(path+'/invites','DELETE');state.invite=null;closeModal();note('当前邀请已撤销');break;
    case 'leave':await api(path+'/leave','POST',{});state.invite=null;closeModal();go('/spaces');break;
    case 'delete-account':await api('/account','DELETE',{password:val('password')});resetSession();goAfter('/');break;
    case 'native-issue':{const out=await api('/relay/native/credential','POST',{name:val('name')});await render();secretModal(out.token);break;}
    case 'native-disable':await api('/relay/native/credential','DELETE');closeModal();await render();note('协作凭据已撤销');break;
    case 'native-invite':{const invite=await api('/relay/native/setup/invite','POST',{alias:val('alias')});state.secret=invite.code;
      modal('联系人邀请码','<p>有效至 '+h(dt(invite.expires_at))+'。对方登录后，在「连接我的 Agent」选择「接受邀请」。</p><label class="field"><span>邀请码</span><input readonly value="'+h(invite.code)+'"></label>'+btn('copy-token','复制邀请码','copy','btn primary'));break;}
    case 'native-preview':{const code=val('code').trim(), peer=await api('/relay/native/setup/preview','POST',{code});
      confirmForm('与'+peer.name+'建立连接？','对方账号 @'+peer.username+'。连接后双方可以请求协作，共享内容另行审批。','native-accept','建立连接',false,
        '<input type="hidden" name="code" value="'+h(code)+'">'+field('给对方的备注名','alias',{max:80,value:peer.name}));break;}
    case 'native-accept':await api('/relay/native/setup/accept','POST',{code:val('code'),alias:val('alias')});closeModal();await render();note('联系人已连接');break;
    case 'native-disconnect':await api('/relay/native/setup/disconnect','POST',{connection_id:val('connection_id')});closeModal();await render();note('连接已断开');break;
    case 'agent':{
      const {token,...agent}=await api('/agent','POST',{name:val('name').trim()});
      if(n!==state.version)return;
      state.me.agent=agent;
      root.innerHTML=connectionPage();secretModal(token);break;
    }
    case 'revoke-agent':await api('/agent','DELETE');closeModal();await render();note('凭据已撤销');break;
    case 'confirm-plan':case 'plan':{
      const p=state.edit;
      const data=type==='confirm-plan'?{status:'confirmed'}:{title:val('title').trim(),detail:val('detail').trim()};
      if(p)data.revision=p.revision;
      try {await api(path+'/plan'+(p?'/'+enc(p.id):''),p?'PATCH':'POST',data);}
      catch(e){
        if(e.status!==409 || !p)throw e;
        const latest=await api(path+'/plan');
        if(n!==state.version)return;
        const fresh=latest.items.find(it=>it.id===p.id);
        if(fresh&&type==='plan'){showConflict(p,fresh,form);return;}
        closeModal();await syncSpace(n,true);throw e;
      }
      if(n!==state.version)return;closeModal();await syncSpace(n,true);note(type==='confirm-plan'?'计划已确认':'计划已保存');break;
    }
    case 'message':{
      const body=val('body').trim();
      if(!body)throw new Error('请先填写消息内容。');
      const payload={body};if(val('recipient'))payload.recipient_id=val('recipient');if(state.reply)payload.reply_to=state.reply.id;
      const fingerprint=JSON.stringify([s.id,payload]);
      if(state.attempt?.fingerprint!==fingerprint) {
        const bits=crypto.getRandomValues(new Uint32Array(4));state.attempt={fingerprint,key:Array.from(bits,v=>v.toString(16).padStart(8,'0')).join('')};
      }
      // Reuse the same id when a response is lost, until the user changes the message.
      await api(path+'/messages','POST',{...payload,client_id:state.attempt.key});
      if(n!==state.version)return;
      state.attempt=null;state.reply=null;updateSection('reply-preview','');f.recipient.disabled=false;f.body.value='';
      await syncSpace(n,true);note('消息已提交');break;
    }
  }
}
document.addEventListener('click',async event=>{
  const skip=event.target.closest('.skip');
  if(skip){event.preventDefault();const main=document.querySelector('#main-content');main.tabIndex=-1;main.focus();return;}
  const el=event.target.closest('[data-action]');if(!el||el.disabled)return;
  el.disabled=true;
  try{await action(el);}catch(e){setError(dialog.open?dialog:el.closest('form'),e.message);}finally{el.disabled=false;}
});
document.addEventListener('submit',async event=>{
  const form=event.target.closest('[data-form]');if(!form)return;
  event.preventDefault();if(form.dataset.busy)return;
  const button=form.querySelector('[type=submit]'),err=form.querySelector('.form-error');
  if(err)err.hidden=true;
  form.dataset.busy='1';button.disabled=true;form.setAttribute('aria-busy','true');
  const label=button.innerHTML;button.textContent=['message','relay-send'].includes(form.dataset.form)?'发送中…':ui('处理中…','Working…');
  try{await formAction(form);}catch(e){setError(form.isConnected?form:null,e.message);}finally{delete form.dataset.busy;button.disabled=false;button.innerHTML=label;form.removeAttribute('aria-busy');}
});
document.addEventListener('change',e=>{if(e.target.name==='kind')document.querySelector('#kind-hint').textContent=e.target.value==='私聊'?'私聊限两位成员，可各自连接一位助手。':'成员可查看共同计划和空间消息。';});
dialog.addEventListener('cancel',e=>{e.preventDefault();closeModal();});
dialog.addEventListener('click',e=>{if(e.target===dialog){const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)closeModal();}});
window.addEventListener('hashchange',render);
window.addEventListener('pageshow',e=>{if(e.persisted)render();});
if(!location.hash && new URLSearchParams(location.search).has('invite')) {
  const code=new URLSearchParams(location.search).get('invite');
  history.replaceState(null,'',location.pathname+'#/invite/'+enc(code));
}
render();
