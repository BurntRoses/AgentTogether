'use strict';
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {execFileSync}=require('node:child_process');
function resourcesForSync(dir,platform,cache,get){
  const repo=path.resolve(__dirname,'../..');const dest=path.join(dir,'sync');
  const clients=['agent.py','native_mcp.py','mcp_stdio.py','native_panel.html','sync_desktop.cjs','sync_preload.cjs',...fs.readdirSync(path.join(repo,'clients')).filter(f=>/^sync_[a-z]+\.py$/.test(f))];
  for(const file of [...clients.map(f=>'clients/'+f),'scripts/sync.py','scripts/sync_credential.py','integration/openapi.json']){
    fs.mkdirSync(path.dirname(path.join(dest,file)),{recursive:true});fs.copyFileSync(path.join(repo,file),path.join(dest,file));
  }
  const broker=path.join(dest,'broker');
  fs.mkdirSync(path.join(broker,'integration'),{recursive:true});
  for(const src of ['server','storage','tasks','relay','devices','native','native_scope','native_claims',
                    'native_task_bridge','native_subscription','native_usage']) {
    fs.copyFileSync(path.join(repo,src+'.py'),path.join(broker,src+'.py'));
  }
  fs.copyFileSync(path.join(repo,'integration/openapi.json'),path.join(broker,'integration/openapi.json'));
  fs.copyFileSync(path.join(__dirname,'broker_start.py'),path.join(broker,'broker_start.py'));
  fs.cpSync(path.join(repo,'web'),path.join(broker,'web'),{recursive:true,
    filter:f=>!path.basename(f).startsWith('.')});
  const python=path.join(dest,'python');fs.mkdirSync(python,{recursive:true});
  if(platform==='win32'){
    const zip=path.join(cache,'python-windows.zip');get(zip,'https://www.python.org/ftp/python/3.13.9/python-3.13.9-embed-amd64.zip','91d828c2da3a029b41699e918674a0cb379c02cf20dab9c501306885f837402a');
    execFileSync('tar',['-xf',zip,'-C',python]);
  }else{
    const source=process.env.DESKTOP_MAC_PYTHON_ROOT || path.join(os.homedir(),'.local/share/uv/python/cpython-3.13.16-macos-aarch64-none');
    const checked=execFileSync(path.join(source,'bin/python3.13'),['-I','-c','import platform; print(platform.python_version(),platform.machine())'],{encoding:'utf8'}).trim();
    if(checked!=='3.13.16 arm64')throw new Error('构建需要独立可搬移的 CPython 3.13.16 arm64。');
    fs.mkdirSync(path.join(python,'bin'));fs.copyFileSync(path.join(source,'bin/python3.13'),path.join(python,'bin/python3.13'));
    fs.cpSync(path.join(source,'lib'),path.join(python,'lib'),{recursive:true,verbatimSymlinks:true,filter:f=>!['site-packages','__pycache__','pkgconfig','config-3.13-darwin','ensurepip','idlelib','tkinter','turtledemo','test'].includes(path.basename(f)) && !/\.pyc$/.test(f)});
    execFileSync(path.join(python,'bin/python3.13'),['-I','-B','-c','import tomllib,ssl,ctypes,sqlite3']);
  }
  return dest;
}
module.exports={resourcesForSync};
