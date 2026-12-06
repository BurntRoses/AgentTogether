'use strict';
const path=require('node:path');
const fs=require('node:fs/promises');
const execFile=require('node:util').promisify(require('node:child_process').execFile);
const {dialog,app,ipcMain,powerMonitor}=require('electron');
const resources=app.isPackaged ? path.join(process.resourcesPath,'sync') : path.resolve(__dirname,'../..');
const preload=path.join(resources,'clients','sync_preload.cjs');
const {registerSyncIpc,createSyncClient,saveSyncCredential}=require(path.join(resources,'clients','sync_desktop.cjs'));
function syncRuntime(){
  if(!app.isPackaged && process.env.AGENTTOGETHER_PYTHON)return path.resolve(process.env.AGENTTOGETHER_PYTHON);
  return path.join(process.resourcesPath,'sync','python',process.platform==='win32'?'python.exe':'bin/python3.13');
}
function wireSync({home,context,human,store,localWelcomeAllowed}) {
  const clients=new WeakMap();
  let choosing=false;
  let sessionVersion=0;
  home.webContents.session.cookies.on('changed',(_event,cookie)=>{
    if(cookie.name==='at_session')sessionVersion++;
  });
  powerMonitor.on('lock-screen',()=>sessionVersion++);
  function isLocalWelcome(event) {
    if(!localWelcomeAllowed() || event.sender!==home.webContents || !event.senderFrame ||
      event.senderFrame!==home.webContents.mainFrame)return false;
    const url=new URL(event.senderFrame.url);
    return url.origin===store.state.origin && url.pathname==='/' && url.hash.split('?')[0]==='#/desktop';
  }
  let discovery;
  ipcMain.handle('agenttogether:find-local-apps',async(event,...args)=>{
    if(args.length || !isLocalWelcome(event))return {ok:false};
    try {
      if(!discovery)discovery=execFile(syncRuntime(),['-I','-B',path.join(resources,'clients','sync_discovery.py')],
        {timeout:4000,maxBuffer:4096,windowsHide:true}).finally(()=>{discovery=null;});
      const {stdout}=await discovery;
      return isLocalWelcome(event)?{ok:true,apps:JSON.parse(stdout)}:{ok:false};
    } catch {return {ok:false};}
  });
  function capture() {
    const c=context();return c && {...c,sessionVersion};
  }
  function scope(c) {
    const {owner_id,device_id}=c.feed.account;
    return JSON.stringify([c.origin,owner_id,device_id]);
  }
  // Legacy unscoped paths have no recorded owner and require a new native selection.
  const workspaces=c=>store.state.workspaceSelections?.[scope(c)] || [];
  function trusted(event) {
    const c=context();if(!c || !event.senderFrame)return false;
    try{return event.sender===home.webContents && event.senderFrame===home.webContents.mainFrame && new URL(event.senderFrame.url).origin===c.origin;}catch{return false;}
  }
  async function identity(event,c) {
    const current=()=>c && c.sessionVersion===sessionVersion && trusted(event) && context()?.feed===c.feed;
    if(!current())throw new Error('请在已配对电脑的控制中心登录。');
    const [owner]=await Promise.all([human('me'),c.feed.api.snapshot(c.feed.account)]);
    if(owner.id!==c.feed.account.owner_id || !current())throw new Error('登录账号与当前设备不一致。');
  }
  ipcMain.handle('agenttogether:choose-workspace',async(event,...args)=>{
    const c=capture();
    const denied={ok:false,error:{code:'denied',message:'请在配对设备的控制中心登录本人账号后选择工作区。'}};
    if(args.length || !trusted(event))return denied;
    if(choosing)return {ok:false,error:{code:'busy',message:'请先完成当前目录选择。'}};
    choosing=true;
    try {
      await identity(event,c);
      const result=await dialog.showOpenDialog(home,{
        title:'选择 WorkBuddy 工作区',buttonLabel:'选择工作区',
        defaultPath:workspaces(c).at(-1) || app.getPath('home'),
        properties:process.platform==='win32'?['openDirectory','dontAddToRecent']:['openDirectory']
      });
      if(result.canceled)return {ok:true,cancelled:true};
      const selected=result.filePaths;
      const invalid={ok:false,error:{code:'invalid_directory',message:'无法读取所选目录，请重新选择工作区。'}};
      if(selected.length!==1 || !path.isAbsolute(selected[0]))return invalid;
      await identity(event,c);
      let directory;
      try {
        directory=await fs.realpath(selected[0]);
        if(!(await fs.stat(directory)).isDirectory())return invalid;
      } catch {return invalid;}
      await identity(event,c);
      const previous=workspaces(c);
      if(!previous.includes(directory)) {
        try {store.change({workspaceSelections:{...store.state.workspaceSelections,[scope(c)]:[...previous,directory]}});}
        catch {return {ok:false,error:{code:'save_failed',message:'未能保存工作区，请检查本机设置目录的权限。'}};}
      }
      return {ok:true};
    } catch {return denied;} finally {choosing=false;}
  });
  registerSyncIpc({ipcMain,trusted,
    getClient(event) {
      const c=capture();const a=c.feed.account;const python=syncRuntime();
      const sync=createSyncClient({python,script:path.join(resources,'scripts','sync.py'),deviceId:a.device_id,server:c.origin,
        stateDir:path.join(app.getPath('userData'),'sync',a.owner_id,a.device_id), workspaces:workspaces(c)});
      clients.set(event,c);
      return async(op,body)=>{
        try {
          await identity(event,c);
          const result=await sync(op,body);
          await identity(event,c);
          // A restored plan can predate scoped selection. Do not return its unapproved paths.
          if(result.items?.some(i=>i.adapter_id==='workbuddy' && i.root && !workspaces(c).includes(i.root)))
            return {ok:false,error:{code:'unknown_plan',message:'请重新选择工作区并预览。'}};
          return result;
        } catch {return {ok:false,error:{code:'unavailable',message:'请检查本人登录、设备授权及本机同步程序。'}};}
      };
    },
    async confirm({event,operation,plan,items}) {
      const c=clients.get(event);await identity(event,c);
      const description=items.map(i=>[i.name,i.config_path || '手动接入',i.diff?.map(d=>`${d.op}  ${d.field}`).join('\n')].filter(Boolean).join('\n')).join('\n\n');
      const removal=plan.mode==='uninstall';const rollback=operation==='rollback';
      const response=await dialog.showMessageBox(home,{type:'question',title:'本机安装授权',message:rollback?'撤销所选配置变更？':removal?'移除所选安装的配置？':'允许所选安装连接此账号？',
        detail:`${description}\n\n${c.origin}\n${rollback||removal?'仅调整列出的配置。':'将按预览更新配置，向此次安装签发独立身份，并把凭据保存在系统凭据库。'}`,buttons:['取消',rollback?'撤销变更':removal?'移除配置':'确认配置及身份'],defaultId:0,cancelId:0});
      if(response.response!==1)return false;await identity(event,c);return true;
    },
    async bindInstallation({event,item}) {
      const c=clients.get(event);await identity(event,c);
      if(!/^[a-f0-9]{32}$/.test(item.installation_id)||item.credential_ref?.service!=='AgentTogether.Sync')throw new Error('安装标识无效。');
      const account=c.feed.account;const claims={installation_id:item.installation_id,name:item.name};
      const issued=await human(`devices/${account.device_id}/installations`,claims);
      if(!issued.code || !trusted(event) || context()?.feed!==c.feed)throw new Error('授权状态已变化。');
      const bound=await c.feed.api.request('bind',account.token,{installation_id:item.installation_id,code:issued.code});
      if(bound.owner_id!==account.owner_id || !bound.agent_id || (bound.installation_id && bound.installation_id!==item.installation_id))throw new Error('安装身份不匹配。');
      await identity(event,c);
      await saveSyncCredential({python:syncRuntime(),script:path.join(resources,'scripts','sync_credential.py'),server:c.origin,installationId:item.installation_id,token:bound.token});
    }
  });
}
module.exports={wireSync,preload};
