'use strict';
const path=require('node:path');
const {spawnSync}=require('node:child_process');

function signOptions(env) {
  const identity=env.DESKTOP_MAC_SIGN_IDENTITY, keychain=env.DESKTOP_MAC_SIGN_KEYCHAIN;
  if (!identity && !keychain) return undefined;
  if (!identity?.startsWith('Developer ID Application: ') || !keychain || !path.isAbsolute(keychain))
    throw Error('请指定 Developer ID Application 身份和专用签名钥匙串的绝对路径。');
  return {identity,keychain,continueOnError:false,preAutoEntitlements:false};
}

function requirement(file) {
  const r=spawnSync('/usr/bin/codesign',['-d','-r-',file],{encoding:'utf8'});
  const expression=/^(?:# )?designated => (.+)$/m.exec(r.stdout+'\n'+r.stderr)?.[1];
  if (r.status!==0 || !expression) throw Error('无法取得签名要求：'+file);
  return expression;
}
function accepts(file,expression) {
  const r=spawnSync('/usr/bin/codesign',['--verify','--strict','-R='+expression,file],{encoding:'utf8'});
  if (r.error || r.signal) throw Error('无法完成签名验证：'+file);
  return r.status===0;
}
function compareReaders(previous,candidate) {
  const readers={desktop:'.',installation:'Contents/Resources/sync/python/bin/python3.13'};
  const checks={};
  for (const [label,rel] of Object.entries(readers)) {
    const old=path.join(previous,rel), next=path.join(candidate,rel);
    const before=requirement(old), after=requirement(next);
    checks[label]={before,after,upgrade:accepts(next,before),rollback:accepts(old,after)};
  }
  return checks;
}
function verifyTeam(bundle,identity) {
  const team=/\(([A-Z0-9]{10})\)$/.exec(identity)?.[1];
  if (!team) throw Error('签名身份缺少开发团队编号。');
  const developer='anchor apple generic and certificate leaf[field.1.2.840.113635.100.6.1.13] exists and certificate leaf[subject.OU] = "'+team+'"';
  if (!accepts(bundle,'identifier "org.agenttogether.desktop" and '+developer) ||
      !accepts(path.join(bundle,'Contents/Resources/sync/python/bin/python3.13'),developer))
    throw Error('设备与安装凭据读取程序未同时通过开发团队签名验证。');
}
module.exports={signOptions,compareReaders,verifyTeam};
