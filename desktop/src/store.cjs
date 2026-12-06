'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {execFile} = require('node:child_process');
const {promisify} = require('node:util');
const run = promisify(execFile);
const {Entry, AsyncEntry} = require('@napi-rs/keyring');
const defaults = () => ({origin:'http://127.0.0.1:8765', shortcut:false, quiet:false, level:'important', muted:[], mutedAgents:[], selected:'', bound:null, feed:null});
function openStore(dir) {
  const file=path.join(dir,'desktop.json');
  fs.mkdirSync(dir,{recursive:true,mode:0o700});
  let state=defaults();
  try { Object.assign(state, JSON.parse(fs.readFileSync(file,'utf8'))); } catch(e) { if(e.code!=='ENOENT') throw new Error('无法读取本机桌面设置。'); }
  const profile=crypto.createHash('sha256').update(dir).digest('hex').slice(0,24);
  const account=b => `${profile}:${b.origin}:${b.device_id}`;
  const service='AgentTogether Desktop';
  const credential=b => new Entry(service,account(b));
  const readPassword=b => new AsyncEntry(service,account(b)).getPassword();
  async function readPasswordQuietly(b) {
    if (process.platform!=='darwin') return readPassword(b);
    const {app}=require('electron');
    const root=app.isPackaged ? path.join(process.resourcesPath,'mac-vault') : path.join(__dirname,'../node_modules/.cache/mac-vault');
    const nativeBinding='@napi-rs/keyring-darwin-arm64';
    const binding=app.isPackaged
      ? path.join(process.resourcesPath,'app.asar.unpacked/node_modules',nativeBinding,'keyring.darwin-arm64.node')
      : require.resolve(nativeBinding,{paths:[path.dirname(require.resolve('@napi-rs/keyring'))]});
    const env={ELECTRON_RUN_AS_NODE:'1'};
    for(const name of ['HOME','CFFIXED_USER_HOME','TMPDIR','PATH','LANG']) {
      if(process.env[name]!==undefined) env[name]=process.env[name];
    }
    // Keep the original app's Keychain identity. The child sets the system UI policy
    // before reading and exits with it still disabled. Only the private pipe carries the token.
    const {stdout}=await run(process.execPath,[path.join(root,'mac-vault-reader.cjs'),binding,service,account(b)],
      {env,timeout:4000,killSignal:'SIGKILL',maxBuffer:64*1024});
    return stdout || null;
  }
  return {state, credential, readPassword, readPasswordQuietly, change(patch) {
    const next={...state,...patch}; const tmp=file+'.tmp';
    fs.writeFileSync(tmp,JSON.stringify(next),{mode:0o600}); fs.renameSync(tmp,file); Object.assign(state,next);
  }};
}
module.exports={openStore};
