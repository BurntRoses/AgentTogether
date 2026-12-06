// Main-process bridge. Paths and broker origin come from desktop settings / native pickers.
const { spawn } = require('node:child_process');
const path = require('node:path');

const operations = new Set(['discover', 'plan', 'confirm', 'apply', 'verify', 'status',
  'reconcile', 'rollback', 'uninstall', 'cancel', 'begin-bind', 'finish-bind']);

function createSyncClient({python, script = path.resolve(__dirname, '../scripts/sync.py'),
  stateDir, codexHomes = [], workspaces = [], server, credentialDir, deviceId}) {
  if (!path.isAbsolute(python) || !path.isAbsolute(script) || !path.isAbsolute(stateDir))
    throw new TypeError('请在桌面主进程设置 Python、脚本和状态目录的绝对路径。');
  const args = ['--state-dir', stateDir];
  for (const home of codexHomes) args.push('--codex-home', home);
  for (const workspace of workspaces) args.push('--workspace', workspace);
  if (deviceId) args.push('--device-id', deviceId);
  if (server) args.push('--server', server);
  if (credentialDir) args.push('--credential-dir', credentialDir);
  return async function sync(operation, request = {}, { signal } = {}) {
    if (!operations.has(operation)) throw new TypeError('未知同步操作。');
    const input = Buffer.from(JSON.stringify(request), 'utf8');
    if (input.length > 65536) throw new RangeError('同步请求过大。');
    return new Promise((resolve, reject) => {
      const child = spawn(python, ['-I', '-B', script, operation, ...args],
        {stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true, signal});
      const chunks = [];
      let length = 0;
      child.on('error', reject);
      child.stdout.on('data', chunk => {
        length += chunk.length;
        if (length <= 4 * 1024 * 1024) chunks.push(chunk);
        else child.kill();
      });
      child.on('close', () => {
        try {
          const reply = JSON.parse(Buffer.concat(chunks).toString('utf8'));
          if (typeof reply.ok !== 'boolean') throw new Error();
          resolve(reply);
        } catch {
          reject(new Error('本机同步进程未返回完整结果，请重新读取计划状态。'));
        }
      });
      child.stdin.on('error', err => { if (err.code !== 'EPIPE') reject(err); });
      child.stdin.end(input);
    });
  };
}

const channel = 'agenttogether:sync';
const publicOps = new Set(['discover','plan','confirm','apply','verify','status','reconcile','rollback',
  'uninstall','cancel','authorize']);

function credentialChange(action, { python, script = path.resolve(__dirname, '../scripts/sync_credential.py'),
  server, installationId, token, credentialDir }) {
  if (!path.isAbsolute(python) || !path.isAbsolute(script) || !/^[0-9a-f]{32}$/.test(installationId))
    throw new TypeError('请核对本机安装和凭据程序路径。');
  const args = ['-I', '-B', script, action, '--server', server, '--installation', installationId];
  if (credentialDir) args.push('--credential-dir', credentialDir);
  if (action === 'put' && (typeof token !== 'string' || !/^[A-Za-z0-9._~+/-]+=*$/.test(token) || token.length > 256))
    throw new TypeError('请提供绑定返回的安装凭据。');
  return new Promise((resolve, reject) => {
    const child = spawn(python, args, {stdio: ['pipe','ignore','ignore'], windowsHide: true});
    child.on('error', reject);
    child.on('close', code => code === 0 ? resolve() : reject(new Error('系统未能保存本次凭据变更。')));
    child.stdin.on('error', err => { if (err.code !== 'EPIPE') reject(err); });
    child.stdin.end(action === 'put' ? token : '');
  });
}

const saveSyncCredential = opts => credentialChange('put', opts);
const removeSyncCredential = opts => credentialChange('remove', opts);
const fail = (code, message) => ({ok:false, error:{code, message}});

function registerSyncIpc({ipcMain, getClient, trusted, confirm, bindInstallation}) {
  if ([getClient, trusted, confirm].some(fn => typeof fn !== 'function')) throw new TypeError('缺少主窗口授权回调。');
  ipcMain.handle(channel, async (event, operation, request = {}) => {
    const allowed = () => trusted(event) === true;
    if (!allowed() || !publicOps.has(operation)) return fail('denied','无权操作本机同步。');
    if (!request || typeof request !== 'object' || Array.isArray(request) ||
        Object.keys(request).some(key => !['plan_id','installation_ids','mode'].includes(key)))
      return fail('invalid_request','无效的同步参数。');
    const sync = await getClient(event);
    const run = (op, body) => allowed() ? sync(op, body) : fail('denied','当前窗口已失去授权。');
    if (['confirm','rollback','authorize'].includes(operation)) {
      const plan = await run('status', {plan_id:request.plan_id});
      if (!plan.ok) return plan;
      const ids = request.installation_ids ?? (operation === 'confirm' ? [] : plan.selected);
      if (!Array.isArray(ids) || !ids.length) return fail('invalid_selection','请选择配置项目。');
      const items = plan.items.filter(i => ids.includes(i.installation_id));
      if (items.length !== ids.length) return fail('invalid_selection','请重新核对选择。');
      if (!allowed() || await confirm({event,operation,plan,items}) !== true)
        return fail('cancelled','用户取消了本次操作。');
    }
    if (operation !== 'authorize' && (operation !== 'apply' || !bindInstallation)) return run(operation, request);
    if (!bindInstallation) return fail('unavailable','桌面尚未连接安装授权。');
    let plan = operation === 'apply' ? await run('apply', request) : await run('status', {plan_id:request.plan_id});
    if (!plan.ok) return plan;
    const ids = request.installation_ids ?? plan.selected;
    for (const id of ids) {
      const item = plan.items.find(i => i.installation_id === id);
      if (!item || !plan.selected.includes(id) || !['configured','unchanged'].includes(item.result?.status)) continue;
      const one = {plan_id:plan.plan_id, installation_ids:[id]};
      let checked = await run('verify', one);
      if (!checked.ok) return checked;
      plan = checked;
      if (checked.items.find(i => i.installation_id === id).observation.status !== 'needs_authorization') continue;
      const claim = await run('begin-bind', {...one, explicit:operation === 'authorize'});
      if (!claim.ok) {
        itemFor(plan, id).binding = claim.error.code;
        continue;
      }
      let stored = false;
      try {
        if (allowed()) {
          await bindInstallation({event, item, plan});
          stored = true;
        }
      } catch {
        // Ticket exchange or OS storage can fail after the broker consumes the one-time code.
        // Never expose its response body or automatically issue a replacement.
      }
      const end = await run('finish-bind', {...one, ticket:claim.ticket, stored});
      if (!end.ok) return end;
      checked = await run(stored ? 'verify' : 'status', stored ? one : {plan_id:plan.plan_id});
      if (!checked.ok) return checked;
      plan = checked;
    }
    return plan;
  });
  return () => ipcMain.removeHandler(channel);
}

function itemFor(plan, id) { return plan.items.find(item => item.installation_id === id); }

module.exports = {createSyncClient, registerSyncIpc, saveSyncCredential, removeSyncCredential};
