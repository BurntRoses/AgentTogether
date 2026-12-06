'use strict';
const {app,BrowserWindow,Menu,Tray,nativeImage,nativeTheme,Notification,powerMonitor,screen,ipcMain,globalShortcut,session,shell} = require('electron');
const path=require('node:path');
const fs=require('node:fs');
const {pathToFileURL}=require('node:url');
const {DeviceAPI,Feed,brokerOrigin,objectRows,shouldNotify}=require('./device.cjs');
const {openStore}=require('./store.cjs');
const syncBridge=require('./sync.cjs');
const product='AgentTogether';
const appId='org.agenttogether.desktop';
const activator='{0DFAC25E-4962-43F5-8B8D-DB16A1ED9CA8}';
const chord='CommandOrControl+Shift+Space';
const panelFile=path.join(__dirname,'panel.html');
let localService, startingService, firstLocalLaunch=false, homeReady=false;
const recoveryFile=path.join(__dirname,'offline.html');
const recoveryURL=pathToFileURL(recoveryFile).href;
function usesBundledService() {
  return app.isPackaged && (firstLocalLaunch || store.state.origin==='http://127.0.0.1:'+store.state.localPort);
}
async function ensureService() {
  if(!usesBundledService() || localService?.origin===store.state.origin)return;
  if(!startingService)startingService=(async()=>{
    const resources=path.join(process.resourcesPath,'sync');
    const python=path.join(resources,'python',process.platform==='win32'?'python.exe':'bin/python3.13');
    const service=await require('./local-broker.cjs').startBroker(python,path.join(resources,'broker'),
      path.join(app.getPath('userData'),'broker','collaboration.sqlite3'),store.state.localPort || 0);
    if(quitting || !usesBundledService()){service.stop();return;}
    try{store.change({origin:service.origin,localPort:service.port});}
    catch(error){service.stop();throw error;}
    if(localService && localService!==service)localService.stop();
    firstLocalLaunch=false;
    localService=service;
    service.child.once('exit',()=>{
      if(localService!==service)return;
      localService=null;
      if(quitting || store.state.origin!==service.origin)return;
      stopFeed(); status='本机服务已停止'; send();
      ++homeRequest;
      home.loadFile(recoveryFile,{query:{reason:'local'}}).catch(()=>{});
    });
  })().finally(()=>{startingService=null;});
  await startingService;
}
let home,panel,tray,store,web,feed,timer,quitting=false,locked=false,changing=false;
let status='未配对', hint='', online=false, all=false, due=0, failures=0;
const banners=new Map();
if (process.platform==='win32') { app.setAppUserModelId(appId); app.setToastActivatorCLSID(activator); }
if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance',()=>{if(home) showHome();});
  app.whenReady().then(start).catch(e=>{require('electron').dialog.showErrorBox(product,e.message); app.quit();});
}
app.on('before-quit',()=>{quitting=true; localService?.stop(); stopFeed(); globalShortcut.unregisterAll();});
app.on('activate',()=>{if(homeReady) showHome();});
app.on('window-all-closed',()=>{});
function inWeb(target) { try {return new URL(target).origin===store.state.origin;} catch {return false;} }
function secure(w,allow) {
  w.webContents.setWindowOpenHandler(()=>({action:'deny'}));
  for(const event of ['will-navigate','will-redirect']) w.webContents.on(event,(e,url)=>{if(!allow(url))e.preventDefault();});
  w.webContents.on('will-attach-webview',e=>e.preventDefault());
}
function configureSession(s) {
  s.setPermissionRequestHandler((_c,_p,cb)=>cb(false)); s.setPermissionCheckHandler(()=>false);
  s.on('will-download',(e,item,contents)=>{
    const expected=store.state.origin+'/agenttogether-mcp.pyz';
    if(locked || !home || contents!==home.webContents || !inWeb(contents.getURL()) ||
      item.getURL()!==expected || item.getURLChain().some(url=>url!==expected)){
      e.preventDefault();return;
    }
    item.setSaveDialogOptions({title:'保存 MCP 连接器',defaultPath:path.join(app.getPath('downloads'),'agenttogether-mcp.pyz')});
  });
}
let homeRequest=0;
function showHome(target) {
  if(locked)return;
  if(target || !inWeb(home.webContents.getURL())) return loadHome(target || '/');
  if(home.isMinimized())home.restore();
  home.show(); home.focus();
}
async function loadHome(route,present=true) {
  const request=++homeRequest;
  let timer;
  try {
    await ensureService();
    if(request!==homeRequest || quitting || locked)return;
    const wanted=store.state.origin+(route==='/' && usesBundledService() ? '/#/desktop' : route);
    // The promise rejects when Chromium stops a navigation. Bound the wait for a private service.
    const deadline=new Promise((_,reject)=>{timer=setTimeout(()=>{
      reject(new Error('连接超时')); if(request===homeRequest)home.webContents.stop();
    },10000);});
    await Promise.race([home.loadURL(wanted),deadline]);
  } catch {
    if(request!==homeRequest || quitting || locked)return;
    await home.loadFile(recoveryFile,{query:{reason:usesBundledService()?'local':'network',
      localOption:app.isPackaged && !store.state.bound && !usesBundledService()?'1':'0'}});
  } finally {clearTimeout(timer);}
  if(present && request===homeRequest && !quitting && !locked){
    if(home.isMinimized())home.restore();
    home.show(); home.focus();
  }
}
function showPanel(settings=false) {
  if(locked || !panel)return;
  const {workArea}=screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
  const height=Math.min(650,workArea.height-20);
  panel.setBounds({x:workArea.x+workArea.width-374,y:workArea.y+12,width:360,height});
  panel.show(); panel.focus(); send();
  if(settings===true)panel.webContents.send('panel:preferences');
}
function clearBanners() { for(const b of banners.values())b.close(); banners.clear(); }
function stopFeed() { clearTimeout(timer); feed?.stop(); feed=null; online=false; clearBanners(); }
function visibleRows() { return feed?.snapshot ? objectRows(feed.snapshot) : []; }
function data() {
  const s=store.state;
  const rows=locked ? [] : visibleRows();
  const projected=rows.map(r=>({route:r.route,title:r.title,status:r.status,muted:s.muted.includes(r.route)}));
  return {origin:s.origin, paired:!!s.bound, retryBinding:!!s.bound && !feed && !restoring && s.bound.origin===s.origin, status, hint, online, all, selected:s.selected, shortcut:s.shortcut, quiet:s.quiet,
    level:s.level, mutedAgents:s.mutedAgents, agents:locked ? [] : (feed?.snapshot?.agents || []).map(a=>({id:a.id,name:a.name})),
    choices:projected.map(r=>({route:r.route,title:r.title})), rows:projected.filter(r=>all || r.route===s.selected), updated:due};
}
function send() { if(panel && !panel.isDestroyed())panel.webContents.send('panel:update',data()); }
function showBanner(e,f) {
  if(!Notification.isSupported()) {hint='系统通知当前不可用。可在快捷面板查看更新。'; return;}
  banners.get(e.route)?.close();
  const b=new Notification({title:product,body:'有一项协作更新，点击查看。',silent:false});
  banners.set(e.route,b);
  b.on('failed',()=>{hint='系统未显示通知，可在快捷面板查看。';send();});
  b.on('click',()=>{if(f===feed && !locked) openObject(e.route,e.cursor).catch(err=>{hint=err.message;send();showPanel();});});
  b.on('close',()=>{if(banners.get(e.route)===b)banners.delete(e.route);});
  try { b.show(); } catch {hint='系统未显示通知，可在快捷面板查看。';}
}
function attach(account,saved) {
  stopFeed(); status='正在同步'; failures=0;
  const f=new Feed(new DeviceAPI(store.state.origin),account,saved,next=>store.change({feed:next}),(s,changes)=>{
    online=true; status='已连接'; due=Date.now();
    const rows=objectRows(s);
    const refs=new Map(f.saved.refs.map(r=>[r.route,r]));
    for(const [route,b] of banners) if(!rows.some(r=>r.route===route) || refs.get(route)?.read){b.close();banners.delete(route);}
    for(const e of changes) if(!locked && shouldNotify(e,rows.find(r=>r.route===e.route),store.state)) showBanner(e,f);
    send();
  });
  feed=f; return tick(f);
}
async function tick(f) {
  if(!f || f!==feed)return;
  clearTimeout(timer);
  let delay=5000;
  try { const more=await f.sync(); failures=0; if(more) delay=50; }
  catch(e) {
    if(f!==feed)return;
    online=false; status='离线 · 等待重连';
    if([401,403].includes(e.status)) {
      if(process.platform==='darwin') {
        // A background sync must not request Keychain authorization to delete an item.
        stopFeed(); status='设备授权已失效'; hint='请在控制中心核对原设备的授权。'; send();
      } else unlink('设备授权已失效，请重新配对。');
      return;
    }
    delay=Math.min(60000,5000 * 2**Math.min(++failures,4))+Math.floor(Math.random()*1000);
  } finally { if(f===feed) { clearTimeout(timer); timer=setTimeout(()=>tick(f),delay); send(); } }
}
function unlink(message) {
  const b=store.state.bound; stopFeed(); all=false; due=0;
  if(b) store.credential(b).deleteCredential();
  store.change({bound:null,feed:null,selected:'',muted:[],mutedAgents:[]});
  status='未配对'; hint=message; send();
}
async function human(pathname,body) {
  const r=await web.fetch(store.state.origin+'/api/'+pathname,{credentials:'include',redirect:'error',cache:'no-store',signal:AbortSignal.timeout(10000),
    method:body?'POST':'GET',headers:body?{'Content-Type':'application/json','Origin':store.state.origin}:{},body:body && JSON.stringify(body)});
  if (!r.ok) throw new Error(r.status===401?'请先在控制中心登录本人账号。':`本人会话返回 ${r.status}。`);
  return r.json();
}
async function pair(code) {
  if(store.state.bound)throw new Error('请先断开当前设备。');
  if(code==null) {
    const p=await human('devices/pair',{name:process.platform==='darwin'?'我的 Mac':'我的 Windows 电脑',platform:process.platform==='darwin'?'macos':'windows'});
    code=p.code;
  }
  const account=await new DeviceAPI(store.state.origin).redeem(code);
  const b={origin:store.state.origin,device_id:account.device_id,owner_id:account.owner_id};
  const vault=store.credential(b);
  try { vault.setPassword(account.token); store.change({bound:b,feed:null,selected:'',muted:[],mutedAgents:[]}); }
  catch { vault.deleteCredential(); throw new Error('未能保存到系统凭据库。请在网页移除刚配对的设备后重试。'); }
  hint=''; await attach(account,null);
}
async function openObject(route,cursor) {
  const f=feed;
  if(!f || locked)throw new Error('请先配对并解锁设备。');
  const s=await f.api.snapshot(f.account);
  const me=await human('me').catch(()=>{showHome('/#/login'); throw new Error('请在控制中心登录，再打开此项。');});
  if(feed!==f || locked || me.id!==f.account.owner_id || !objectRows(s).some(r=>r.route===route)) throw new Error('请核对登录账号及此项的访问权限。');
  store.change({selected:route}); await loadHome(route);
  if(home.webContents.getURL()!==store.state.origin+route)return;
  const e=f.saved.refs.find(r=>r.route===route);
  if(feed===f && e && !e.read && (!cursor || cursor===e.cursor)) {
    await f.api.read(f.account,e.cursor);
    if(feed===f) { const current=f.saved.refs.find(r=>r.cursor===e.cursor); if(current){current.read=true;store.change({feed:f.saved});} }
  }
  send();
}
function shortcut(on) {
  if(on && !globalShortcut.isRegistered(chord) && !globalShortcut.register(chord,()=>{if(panel.isVisible())panel.hide();else showPanel();})) throw new Error('快捷键已被占用。请从菜单栏或托盘打开面板。');
  if(!on)globalShortcut.unregister(chord);
  store.change({shortcut:on});
}
async function command(action,value) {
  if(locked)throw new Error('请先解锁电脑。');
  if(changing)throw new Error('正在处理，请稍候。');
  changing=true;
  try {
    const s=store.state;
    switch(action){
      case 'home': showHome('/'); break;
      case 'hide': panel.hide(); break;
      case 'refresh': if(feed)await tick(feed); else if(s.bound)await restoreBinding(); else showHome('/'); break;
      case 'reconnect': if(data().retryBinding)await restoreBinding(true); break;
      case 'origin': {if(s.bound)throw new Error('请先断开当前设备。'); const origin=brokerOrigin(value); firstLocalLaunch=false; store.change({origin}); hint=''; showHome('/'); break;}
      case 'pair': await pair(value); break;
      case 'unlink': unlink('已移除本机凭据。可在网页设备管理中撤销此设备。'); break;
      case 'shortcut': shortcut(value===true); break;
      case 'quiet': store.change({quiet:value===true}); if(value) clearBanners(); break;
      case 'level': if(['important','milestones','detailed'].includes(value))store.change({level:value}); break;
      case 'scope': all=value==='all'; if(!all && (value==='' || visibleRows().some(r=>r.route===value)))store.change({selected:value}); break;
      case 'mute': if(visibleRows().some(r=>r.route===value))store.change({muted:s.muted.includes(value)?s.muted.filter(r=>r!==value):[...s.muted,value]}); break;
      case 'muteAgent': if(feed?.snapshot?.agents.some(a=>a.id===value))store.change({mutedAgents:s.mutedAgents.includes(value)?s.mutedAgents.filter(i=>i!==value):[...s.mutedAgents,value]}); break;
      case 'open': await openObject(value); break;
      default:throw new Error('未知面板操作。');
    }
    return data();
  } finally { changing=false; send(); }
}
let restoring;
function restoreBinding(allowInteraction=false) {
  const binding=store.state.bound;
  if (!binding || locked || quitting || feed) return;
  if (restoring?.binding===binding) return restoring.pending;
  const current=()=>!locked && !quitting && !feed && store.state.bound===binding && store.state.origin===binding.origin;
  const pending=Promise.resolve().then(async()=>{
    if (binding.origin!==store.state.origin) {
      status='服务地址与设备不匹配'; hint='请核对原设备的服务地址。'; send(); return;
    }
    if (!current()) return;
    status='正在恢复设备连接'; hint=''; send();
    let token;
    try {
      token=allowInteraction===true ? await store.readPassword(binding) : await store.readPasswordQuietly(binding);
    }
    catch {
      if (current()) {
        status='等待本人重新连接';
        hint=process.platform==='darwin'?'请在设置中点“重新连接原设备”，按系统提示解锁或授权。':'请检查系统凭据库，再点“重新连接原设备”。';
        send();
      }
      return;
    }
    if (!current() || store.state.origin!==binding.origin) return;
    if (!token) {
      status='找不到设备凭据'; hint='请检查原设备使用的系统凭据库，再点“重新连接原设备”。'; send(); return;
    }
    hint='';
    await attach({...binding,token},store.state.feed);
  }).finally(()=>{if(restoring?.pending===pending){restoring=null;if(!quitting)send();}});
  restoring={binding,pending};
  return pending;
}
async function start() {
  const profile=app.getPath('userData');
  firstLocalLaunch=!fs.existsSync(path.join(profile,'desktop.json'));
  store=openStore(profile);
  web=session.fromPartition('persist:broker'); configureSession(web); configureSession(session.defaultSession);
  const icon=nativeImage.createFromPath(path.join(__dirname,'icon.png'));
  home=new BrowserWindow({title:product,width:1190,height:808,backgroundColor:nativeTheme.shouldUseDarkColors?'#191d1a':'#fafaf9',minWidth:560,minHeight:430,show:false,icon,
    webPreferences:{session:web,preload:syncBridge.preload,sandbox:true,contextIsolation:true,nodeIntegration:false,webviewTag:false}});
  home.webContents.on('will-navigate',(e,url)=>{
    if(home.webContents.getURL().split('?')[0]!==recoveryURL)return;
    if(url===recoveryURL+'?retry'){e.preventDefault();showHome('/');}
    if(url===recoveryURL+'?settings'){e.preventDefault();showPanel(true);}
    if(url===recoveryURL+'?local' && app.isPackaged && !store.state.bound){
      e.preventDefault(); firstLocalLaunch=true; showHome('/');
    }
  });
  secure(home,inWeb);
  syncBridge.wireSync({home,human,store,localWelcomeAllowed:()=>Boolean(!locked && localService?.origin===store.state.origin),
    context:()=>feed && online && !locked ? {feed,origin:store.state.origin}:null});
  panel=new BrowserWindow({title:'AgentTogether · 快捷面板',show:false,width:360,height:650,minWidth:320,minHeight:340,skipTaskbar:true,icon,
    webPreferences:{sandbox:true,contextIsolation:true,nodeIntegration:false,preload:path.join(__dirname,'preload.cjs')}});
  secure(panel,url=>url===pathToFileURL(panelFile).href); panel.setMenuBarVisibility(false);
  for(const w of [home,panel])w.on('close',e=>{if(!quitting){e.preventDefault();w.hide();}});
  const items=[{label:'打开控制中心',click:()=>showHome('/')},{label:'快捷面板与设置',click:showPanel},{type:'separator'},{label:'退出 AgentTogether（停止通知）',click:()=>app.quit()}];
  Menu.setApplicationMenu(Menu.buildFromTemplate([{label:product,submenu:items},{role:'editMenu'},{role:'viewMenu'}]));
  const trayImage=icon.resize({width:20,height:20}); tray=new Tray(trayImage); tray.setToolTip(product); tray.setContextMenu(Menu.buildFromTemplate(items));
  if(process.platform==='win32') {
    tray.on('click',showPanel);
    const link=path.join(process.env.APPDATA,'Microsoft','Windows','Start Menu','Programs','AgentTogether.lnk');
    if(fs.existsSync(link))shell.writeShortcutLink(link,'update',{target:process.execPath,appUserModelId:appId,toastActivatorClsid:activator});
  }
  function trusted(e) { if(e.sender!==panel.webContents || !e.senderFrame || e.senderFrame!==panel.webContents.mainFrame || e.senderFrame.url!==pathToFileURL(panelFile).href)throw new Error('无权限。'); }
  ipcMain.handle('panel:get',e=>{trusted(e);return data();});
  ipcMain.handle('panel:act',async(e,a,v)=>{trusted(e);return command(a,v);});
  powerMonitor.on('lock-screen',()=>{locked=true;panel.hide();clearBanners();send();});
  const reconnect=()=>{if(feed)tick(feed);else restoreBinding();};
  powerMonitor.on('unlock-screen',()=>{locked=false;reconnect();});
  powerMonitor.on('resume',reconnect);
  if(store.state.shortcut)try{shortcut(true);}catch(e){store.change({shortcut:false});hint=e.message;}
  await panel.loadFile(panelFile);
  // A background launch starts the same workspace and notification feed without raising a window.
  await loadHome('/',!app.commandLine.hasSwitch('start-in-background'));
  homeReady=true;
  if(inWeb(home.webContents.getURL()))await restoreBinding();
}
