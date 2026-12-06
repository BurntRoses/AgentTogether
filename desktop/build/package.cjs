'use strict';
// macOS build host. Official upstream archives are verified even when a local mirror is used.
const fs=require('node:fs');
const path=require('node:path');
const {createHash}=require('node:crypto');
const {execFileSync}=require('node:child_process');
const root=path.resolve(__dirname,'..');
const output=path.resolve(process.env.DESKTOP_BUILD_OUTPUT || path.join(root,'../artifacts/desktop'));
const cache=path.join(output,'cache');
const meta=require('../package.json');
const ev=meta.devDependencies.electron;
const version=meta.version;
const hashes={ 'darwin-arm64':'dc75a922132e76691ab5fbbbd35c57faf0f584752ceb047cdb1cd207b3711eec', 'win32-x64':'e7677a96d51a3c6f4eb6b3d9fc68600f50720e31b9d9ce2f5afab1bbe091348d'};
const nsisHash='9877df902530f96357d13a7a31ae2b9df67f48b11ffc9a1700a7c961574ec5fa';
const run=(exe,args,extra={})=>execFileSync(exe,args,{stdio:'inherit',...extra});
const hash=file=>createHash('sha256').update(fs.readFileSync(file)).digest('hex');
function get(file,url,expected){
  if(!fs.existsSync(file)){run('curl',['--fail','--location','--retry','2','--output',file+'.download',url]);fs.renameSync(file+'.download',file);}
  if(hash(file)!==expected)throw new Error('校验失败 '+path.basename(file));
}
function manifest(dir,dest){
  const lines=[];
  function walk(rel){for(const name of fs.readdirSync(path.join(dir,rel))){const entry=path.join(rel,name);const nsis=entry.split(path.sep).join('\\');
    if(fs.statSync(path.join(dir,entry)).isDirectory()){walk(entry);lines.push(`RMDir "$INSTDIR\\${nsis}"`);}else lines.push(`Delete "$INSTDIR\\${nsis}"`);}}
  walk('');fs.writeFileSync(dest,lines.join('\n'));
}
async function build(target,dir,installer){
  const [platform,arch]=target.split('-'),stage=path.join(dir,'app');
  fs.mkdirSync(stage,{recursive:true});
  const archive=`electron-v${ev}-${target}.zip`;
  get(path.join(cache,archive),`https://github.com/electron/electron/releases/download/v${ev}/${archive}`,hashes[target]);
  fs.cpSync(path.join(root,'src'),path.join(stage,'src'),{recursive:true});
  fs.writeFileSync(path.join(stage,'package.json'),JSON.stringify({name:meta.name,productName:'AgentTogether',version,main:meta.main}));
  const binding='@napi-rs/keyring-'+(platform==='darwin'?'darwin-arm64':'win32-x64-msvc');
  const keyring=path.dirname(require.resolve('@napi-rs/keyring/package.json'));
  for(const [name,src] of [['@napi-rs/keyring',keyring],[binding,path.dirname(require.resolve(binding+'/package.json',{paths:[keyring]}))]]){
    fs.cpSync(src,path.join(stage,'node_modules',name),{recursive:true,dereference:true});
  }
  const sync=require('./sync-runtime.cjs').resourcesForSync(dir,platform,cache,get);
  const extraResource=[sync];
  if(platform==='darwin') extraResource.push(require('./mac-vault.cjs').buildMacVault(path.join(dir,'mac-vault'),arch));
  const {packager}=await import('@electron/packager');
  const mac=require('./mac-upgrade.cjs');
  const signing=platform==='darwin' ? mac.signOptions(process.env) : undefined;
  const [bundle]=await packager({name:'AgentTogether',dir:stage,out:dir,tmpdir:dir,platform,arch,electronVersion:ev,electronZipDir:cache,
    extraResource,asar:{unpack:'**/*.node'},prune:false,osxSign:signing,appVersion:version,appBundleId:'org.agenttogether.desktop',appCategoryType:'public.app-category.productivity',
    icon:path.join(__dirname,'brand'),win32metadata:{CompanyName:'AgentTogether',FileDescription:'AgentTogether Desktop'},download:{unsafelyDisableChecksums:false}});
  if(platform==='darwin'){
    const app=path.join(bundle,'AgentTogether.app');
    if (signing) mac.verifyTeam(app,signing.identity);
    else run('codesign',['--force','--deep','--sign','-',app]);
    run('codesign',['--verify','--deep','--strict',app]);
    if (process.env.DESKTOP_MAC_UPGRADE_FROM) {
      const checks=mac.compareReaders(fs.realpathSync(process.env.DESKTOP_MAC_UPGRADE_FROM),app);
      if (!Object.values(checks).every(r=>r.upgrade && r.rollback))
        throw Error('候选和旧版的设备或安装签名不兼容，已停止生成覆盖升级镜像。');
    }
    const imageRoot=path.join(dir,'image');fs.mkdirSync(imageRoot);
    fs.renameSync(app,path.join(imageRoot,'AgentTogether.app'));fs.symlinkSync('/Applications',path.join(imageRoot,'Applications'));
    run('hdiutil',['create','-volname','AgentTogether','-srcfolder',imageRoot,'-fs','HFS+','-format','UDZO',installer]);
  }else{
    const archive=path.join(cache,'nsis.7z');get(archive,'https://github.com/electron-userland/electron-builder-binaries/releases/download/nsis-3.0.4.1/nsis-3.0.4.1.7z',nsisHash);
    const nsis=path.join(dir,'nsis');fs.mkdirSync(nsis);run('tar',['-xf',archive,'-C',nsis]);
    const list=path.join(dir,'files.nsh');manifest(bundle,list);
    run(path.join(nsis,'mac','makensis'),['-V2',`-DPAYLOAD=${bundle}`,`-DOUTPUT=${installer}`,`-DICONFILE=${path.join(__dirname,'brand.ico')}`,`-DMANIFEST=${list}`,`-DVERSION=${version}`,path.join(__dirname,'install.nsi')],{env:{...process.env,NSISDIR:nsis}});
  }
}
async function main(){
  const targets=new Set(process.argv.length>2?process.argv.slice(2):Object.keys(hashes));
  const jobs=[];
  fs.mkdirSync(cache,{recursive:true,mode:0o700});
  try{
    for(const target of targets){
      if(!Object.hasOwn(hashes,target))throw new Error('请选择 darwin-arm64 或 win32-x64');
      const suffix=target==='darwin-arm64'?'mac-arm64.dmg':'windows-x64-setup.exe';
      const name=`AgentTogether-${version}-${suffix}`;
      const staging=path.join(output,'.build-'+target);
      // Exclusive creation reserves this target. Only directories we created enter cleanup.
      fs.mkdirSync(staging,{mode:0o700});
      jobs.push({target,staging,name});
    }
    for(const {target,staging,name} of jobs){
      const work=path.join(staging,'work');
      await build(target,work,path.join(staging,name));
      fs.rmSync(work,{recursive:true});
    }
    // With both targets, keep the first installer's original inode until the second rename succeeds.
    const [first,second]=jobs;
    const publish=job=>fs.renameSync(path.join(job.staging,job.name),path.join(output,job.name));
    const previous=path.join(first.staging,'previous');
    const destination=path.join(output,first.name);
    let saved=false;
    if(second){
      try{fs.linkSync(destination,previous);saved=true;}
      catch(error){if(error.code!=='ENOENT')throw error;}
    }
    publish(first);
    if(second){
      try{publish(second);}
      catch(error){
        if(saved)fs.renameSync(previous,destination);
        else fs.unlinkSync(destination);
        throw error;
      }
    }
  }finally{
    for(const {staging} of jobs)fs.rmSync(staging,{recursive:true,force:true});
  }
}
main().catch(e=>{console.error(e);process.exitCode=1;});
