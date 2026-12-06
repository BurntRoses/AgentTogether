'use strict';

const id = /^[A-Za-z0-9_-]{1,128}$/;
const natural = n => Number.isSafeInteger(n) && n >= 0;
const serviceError = (message, status) => Object.assign(new Error(message), {status});

function brokerOrigin(input) {
  let url;
  try { url = new URL(input); } catch { throw new Error('请输入完整的服务地址。'); }
  const local = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
  if ((url.protocol !== 'https:' && !(local && url.protocol === 'http:')) || url.username || url.password ||
      url.pathname !== '/' || url.search || url.hash) throw new Error('使用 HTTPS 服务地址，或本机 HTTP 地址。');
  return url.origin;
}

function reference(kind, objectId) {
  return ['task', 'approval'].includes(kind) && typeof objectId === 'string' && id.test(objectId)
    ? `/#${kind}/${objectId}` : null;
}

function checkSnapshot(s, account) {
  if (s?.device_id !== account.device_id || s.owner_id !== account.owner_id) throw serviceError('设备身份已变更，请重新配对。', 403);
  if (!natural(s.cursor) || !['agents','connections','tasks','approvals'].every(k => Array.isArray(s[k]))) throw new Error('服务端快照格式异常。');
  return s;
}

function objectRows(s) {
  return [...s.approvals.map(a => ({route:reference('approval', a.handle), title:a.peer_name ? `${a.peer_name} · 协作审批` : '协作审批', status:a.status, agent:a.agent_id})),
    ...s.tasks.map(t => ({route:reference('task', t.id), title:t.title || '协作任务', status:t.status, agent:t.agent_id}))].filter(r => r.route);
}

function advance(saved, page) {
  if (!natural(page?.cursor) || page.cursor < saved.cursor || typeof page.more !== 'boolean' || !Array.isArray(page.events) || (page.more && page.cursor === saved.cursor)) throw new Error('事件游标无效。');
  const refs = new Map(saved.refs.map(e => [e.route,e]));
  const changes = new Map();
  let last = saved.cursor;
  for (const e of page.events) {
    if (!natural(e.cursor) || e.cursor > page.cursor || !natural(e.revision)) throw new Error('事件版本无效。');
    if (e.cursor <= saved.cursor) continue;
    if (e.cursor < last) throw new Error('事件顺序异常。');
    last = e.cursor;
    if (!reference(e.kind,e.object_id) || e.route !== reference(e.kind,e.object_id)) continue;
    const old = refs.get(e.route);
    if (e.read_of != null) {
      if (natural(e.read_of) && old?.cursor === e.read_of) {
        const read = {...old,read:true}; refs.set(e.route,read); changes.delete(e.route);
      }
      continue;
    }
    if (old && (e.cursor <= old.cursor || e.revision < old.revision)) continue;
    const ref = {cursor:e.cursor, revision:e.revision, route:e.route, read:Boolean(e.read_at), status:typeof e.status === 'string' ? e.status : ''};
    refs.delete(e.route);
    refs.set(e.route,ref);
    changes.set(e.route,ref);
  }
  return {saved:{cursor:page.cursor, refs:[...refs.values()].slice(-200)}, changes:[...changes.values()]};
}

const important = new Set(['requested','submitted','result_available','completed','blocked','failed','pending_approval','pending_execution','result_unavailable','paused']);
function shouldNotify(event, row, prefs) {
  if (!row || event.read || prefs.quiet || prefs.muted.includes(row.route) || (row.agent && prefs.mutedAgents.includes(row.agent))) return false;
  const status = event.status || row.status;
  return prefs.level === 'detailed' || important.has(status) || (prefs.level === 'milestones' && ['accepted','dispatched','active','handed_off'].includes(status));
}

class DeviceAPI {
  constructor(origin, fetcher = fetch) { this.origin = brokerOrigin(origin); this.fetcher = fetcher; }
  async request(path, token, body) {
    const headers = {};
    if (token) headers.Authorization = `Bearer ${token}`;
    if (body) headers['Content-Type'] = 'application/json';
    const res = await this.fetcher(this.origin + '/api/device/' + path, {method:body ? 'POST':'GET', headers,
      credentials:'omit', redirect:'error', cache:'no-store', signal:AbortSignal.timeout(12000), body:body && JSON.stringify(body)});
    if (!res.ok) throw serviceError(res.status === 401 || res.status === 403 ? '设备授权无效，请重新配对。' : `设备服务返回 ${res.status}。`, res.status);
    return res.json();
  }
  async redeem(code) {
    if (typeof code !== 'string' || !code.trim() || code.length > 100) throw new Error('请输入有效的一次性配对码。');
    const result = await this.request('redeem', null, {code:code.trim()});
    if (![result?.device_id,result?.owner_id].every(v => typeof v === 'string' && id.test(v)) || typeof result.token !== 'string' || !result.token) throw new Error('配对返回的设备身份不完整。');
    return {device_id:result.device_id, owner_id:result.owner_id, token:result.token};
  }
  snapshot(account) { return this.request('snapshot',account.token).then(s => checkSnapshot(s,account)); }
  events(account,after) { return this.request('events?after=' + after,account.token); }
  read(account,cursor) { return this.request('read',account.token,{cursor}); }
}

// Save each page before dispatching OS notifications. A crash during display can lose a banner,
// but the reference is still in the panel and a restart never repeats a committed banner.
class Feed {
  constructor(api, account, saved, persist, publish) { Object.assign(this,{api,account,saved,persist,publish}); this.active=true; this.lastSnapshot=0; }
  stop() { this.active=false; }
  async sync() {
    if (this.busy) return this.busy;
    this.busy=this.run().finally(() => { this.busy=null; });
    return this.busy;
  }
  async run() {
    const snapshot = async () => {
      const s=await this.api.snapshot(this.account);
      if (!this.active) return;
      this.snapshot=s; this.lastSnapshot=Date.now();
    };
    if (!this.snapshot || Date.now()-this.lastSnapshot > 60000) await snapshot();
    if (!this.active) return;
    if (!this.saved) {
      this.saved={cursor:this.snapshot.cursor, refs:[]}; this.persist(this.saved);
    }
    for (let i=0; i<8 && this.active; i++) {
      let page;
      try { page=await this.api.events(this.account,this.saved.cursor); }
      catch(e) {
        if(e.status!==409) throw e;
        await snapshot();
        if (!this.active) return;
        this.saved={cursor:this.snapshot.cursor, refs:[]}; this.persist(this.saved); this.publish(this.snapshot,[]); return;
      }
      if (!this.active) return;
      const next=advance(this.saved,page);
      if (page.cursor > this.saved.cursor) await snapshot();
      if (!this.active) return;
      const allowed=new Set(objectRows(this.snapshot).map(r=>r.route));
      next.saved.refs=next.saved.refs.filter(e=>allowed.has(e.route));
      if (page.cursor !== this.saved.cursor || next.saved.refs.length!==this.saved.refs.length) this.persist(next.saved);
      this.saved=next.saved; this.publish(this.snapshot,next.changes);
      if (!page.more) return false;
    }
    return true;
  }
}
module.exports = {DeviceAPI, Feed, advance, brokerOrigin, reference, objectRows, shouldNotify};
