'use strict';

const Relay = (() => {
  const states = {requested:'待接单', accepted:'执行中', submitted:'待验收', completed:'已验收', rejected:'已拒绝', revoked:'已撤回',
    paused:'已暂停', cancelled:'已取消', canceled:'已取消', blocked:'遇到阻塞', failed:'执行异常'};
  const events = {created:'发起委托', edited:'更新任务说明', requested:'重新发起', accepted:'接单', rejected:'拒绝接单',
    submitted:'提交验收', completed:'验收完成', revoked:'撤回授权', handed_off:'改派任务', artifact_added:'添加成果', reopened:'重新发起',
    paused:'暂停任务', resumed:'恢复任务', cancelled:'取消任务', canceled:'取消任务', reminded:'发送催办', blocked:'遇到阻塞',
    failed:'执行异常', read:'已读通知', processed:'已处理通知', review_rejected:'退回成果', nudged:'发送催办', returned:'退回成果',
    milestone:'完成里程碑', question:'提出问题', answered:'答复问题', requirements_changed:'更新需求',
    budget_claimed:'登记运行额度', budget_paused:'达到预算上限，已暂停'};
  const commands = {approve:'批准验收',reject:'拒绝并退回',resume:'恢复',nudge:'催办',handoff:'改派',pause:'暂停',cancel:'取消任务'};
  const nextActions = {accept_or_reject:'接单或说明拒绝原因',work_on_delivery:'完成任务并提交成果',review_delivery:'核对成果并验收',
    review_rejection:'查看拒绝原因，决定如何继续',resume:'决定是否恢复任务'};
  const actorKinds = {human:'本人操作',model:'模型',host:'宿主',broker:'中继服务',unknown:'来源未知'};
  const reasons = {owner_paused:'委托人已暂停任务',max_rounds:'已达到运行轮数上限',max_retries:'已达到重试次数上限',
    max_runtime_seconds:'已达到运行时长上限'};
  let detailView, pendingCommand, sendingTask;
  let data, selected, section, request = 0, taskRequest = 0, openedTask, detailRevision, loadedFor;
  let nativeView, nativeHandle, nativeChoice, nativeSending, nativeMessage;
  // The shared sign-in page returns to /relay. Keep the requested record in this tab during sign-in.
  let nativeReturn;
  function rememberNativeLink(){
    const [path,query]=location.hash.slice(1).split('?');
    const params=new URLSearchParams(query);
    if(path==='/relay'&&(params.has('handle')||params.get('view')==='native'))nativeReturn=params;
    else if(!['/relay','/login','/register'].includes(path))nativeReturn=null;
  }
  rememberNativeLink();
  window.addEventListener('hashchange',rememberNativeLink);
  function clearNative() {
    nativeView=null; nativeHandle=null; nativeChoice=null; nativeSending=null; nativeMessage='';
  }
  const drafts = new Map();
  function reset() {
    data=null; selected=null; section='messages'; openedTask=null; detailRevision=null; loadedFor=null;
    detailView=null; pendingCommand=null; sendingTask=null; drafts.clear(); clearNative(); request++; taskRequest++;
  }
  reset();
  const current = () => data?.connections.find(c=>c.id===selected);
  const valid = n => state.version===n && state.view==='relay';
  const draftKey = (id, peer) => JSON.stringify([id, peer]);
  const activeDetail = () => openedTask && dialog.open && dialog.querySelector('[data-relay-detail]');
  const tab = (id,label,glyph,count) => '<button type="button" data-action="relay-section" data-section="'+id+
    '" aria-pressed="'+(section===id)+'">'+icon(glyph)+h(label)+(count==null?'':'<span>'+h(count)+'</span>')+'</button>';
  function tabs() {
    return tab('messages','消息','chat',null)+tab('tasks','任务','plan',data.tasks.length)+tab('native','协作','relay',null);
  }
  function helper() {
    return data.agent ? link('/connect',data.agent.name+(data.agent.active===false?' · 已撤销':''),'link','relay-helper')
                      : link('/connect','接入我的助手','link','relay-helper');
  }
  function page(value) {
    data=value; loadedFor=null; openedTask=null;
    clearNative();
    const search=nativeReturn||routeInfo().search;
    nativeReturn=null;
    if(search.has('handle')||search.get('view')==='native'){
      section='native'; nativeHandle=search.get('handle');
      history.replaceState(null,'',location.pathname+location.search+'#/relay?'+(nativeHandle?'handle='+enc(nativeHandle):'view=native'));
    }
    if(!selected) selected=data.connections.find(c=>!c.revoked_at)?.id || data.connections[0]?.id;
    return shell('relay','<section class="relay"><div class="relay-heading"><div><h1>中继台</h1><div id="relay-helper">'+helper()+
      '</div></div>'+btn('relay-refresh','刷新','refresh','btn secondary small')+'</div>'+
      '<div class="relay-switch" id="relay-tabs" role="group" aria-label="中继视图">'+tabs()+
      '</div><div id="relay-error" role="status"></div><div id="relay-surface"></div></section>');
  }
  function plainEmpty(glyph,title,message,action='') {
    return '<div class="relay-empty"><span class="relay-empty-icon">'+icon(glyph)+'</span><h3>'+h(title)+'</h3><p>'+h(message)+'</p>'+action+'</div>';
  }
  function contactName(c) { return c.alias || c.peer_name || '联系人'; }
  function badgeStatus(s) {
    const tone=['completed','accepted'].includes(s)?'mint':['requested','submitted'].includes(s)?'sand':'';
    return badge(states[s]||s,tone);
  }
  function contactRows() {
    return data.connections.map(c=>{
      const name=contactName(c), chosen=c.id===selected;
      return '<button type="button" class="relay-contact" data-action="relay-peer" data-id="'+h(c.id)+'" aria-pressed="'+chosen+'">'+
        identity(name,c.revoked_at?'peach':'')+'<span><strong>'+h(name)+'</strong><small>'+h(c.revoked_at?'连接已撤销':c.peer_name||'已连接')+
        '</small></span>'+(chosen?icon('check'):'')+'</button>';
    }).join('');
  }
  function mobilePeers() {
    return '<option value="" disabled'+(!current()?' selected':'')+'>选择联系人</option>'+data.connections.map(c=>
      '<option value="'+h(c.id)+'"'+(c.id===selected?' selected':'')+'>'+h(contactName(c)+(c.revoked_at?' · 已撤销':''))+'</option>').join('');
  }
  function inviteButton(label='邀请联系人') { return btn('relay-invite',label,'plus','text'); }
  function conversation() {
    const c=current();
    if(!c) return plainEmpty('users','选择联系人','从连接列表中选择要打开的会话。');
    const name=contactName(c);
    const agent=c.revoked_at?'连接已撤销':c.peer_agent?'对方助手 · '+c.peer_agent:'对方尚未绑定助手';
    return '<div class="relay-thread-head">'+identity(name)+'<div><h2>'+h(name)+'</h2><small>'+
      h(agent)+'</small></div>'+(!c.revoked_at&&c.peer_platform?badge('已核验 · '+c.peer_platform,'mint'):'')+'</div>'+
      (c.revoked_at?plainEmpty('lock','连接已撤销','此连接的消息和发送入口已关闭。'):
      '<div id="relay-log" class="relay-log" role="region" aria-label="会话消息" tabindex="0"></div>'+
      '<form data-form="relay-send" class="relay-compose" data-address="'+h(c.id)+'" data-peer="'+h(c.peer_id)+'">'+
      '<label class="field"><span>发给 '+h(name)+'</span><textarea name="body" maxlength="4000" rows="2" required placeholder="写消息…">'+
      h(drafts.get(draftKey(c.id,c.peer_id))?.body||'')+'</textarea></label><div class="relay-compose-foot">'+errorLine+
      submit('发送','send')+'</div></form>');
  }
  function messageLog(forceEnd=false) {
    const log=document.getElementById('relay-log');
    if(!log)return;
    const list=data.messages.filter(m=>m.connection_id===selected).reverse();
    let lastDay='';
    const markup=list.map(m=>{
      const d=new Date(m.created_at), day=d.toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric'});
      const clock=d.toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false});
      const lead=lastDay!==day?'<div class="relay-day"><span>'+h(day)+'</span></div>':'';
      lastDay=day;
      const out=m.direction==='outgoing';
      const receipt=receiptText(m,out);
      if(m.source==='system')return lead+notice(m,clock,receipt,data.tasks);
      return lead+'<article class="relay-msg '+(out?'out':'in')+'"><div class="relay-msg-meta"><strong>'+h(m.author)+
        '</strong>'+(m.source==='human'?' · 本人':m.source==='agent'?' · Agent':'')+' · <time datetime="'+h(m.created_at)+'">'+
        h(clock)+'</time></div><p>'+h(m.body)+'</p><small>'+icon(m.read_at?'check':'clock')+h(receipt)+'</small></article>';
    }).join('') || (loadedFor!==selected?'<div class="relay-empty">正在读取会话…</div>':
      plainEmpty('chat','还没有消息','写下第一条消息，发送给这位联系人。'));
    const nearEnd=log.scrollHeight-log.clientHeight-log.scrollTop<32;
    if(log.innerHTML!==markup){log.innerHTML=markup;if(forceEnd||nearEnd)log.scrollTop=log.scrollHeight;}
  }
  function taskRows() {
    if(!data.tasks.length)return plainEmpty('plan','还没有委托任务','你发起或接到的任务会出现在这里。');
    return [...data.tasks].sort((a,b)=>b.updated_at.localeCompare(a.updated_at)).map(t=>
      '<button type="button" class="relay-task-row" data-action="relay-task" data-id="'+h(t.id)+'"><span class="relay-doc">'+icon('plan')+
      '</span><span class="relay-task-name"><strong>'+h(t.title)+'</strong><small>'+h(t.owner_id===state.me.id?'我委托的':'我收到的')+
      ' · 第 '+h(t.revision)+' 版 · '+h(dt(t.updated_at))+'</small></span>'+badgeStatus(t.status)+icon('next')+'</button>').join('');
  }
  const nativeStatuses={
    pending_approval:'待批准发送', pending_execution:'待批准执行', dispatched:'已送达',
    result_available:'结果待确认', result_unavailable:'结果访问受限', completed:'已确认结果', denied:'已拒绝', expired:'已过期',
    revoked:'已撤销', paused:'已暂停', active:'生效中', exhausted:'次数已用完', cancelled:'已取消'
  };
  const nativeKinds={ask:'询问',message:'消息',delegate:'委托执行',review:'审查',handoff:'移交执行人',reply:'回复',subscribe:'任务进展订阅'};
  const nativeActions={once:'允许一次',scope:'限定范围允许',deny:'拒绝',revoke:'撤销',pause:'暂停',resume:'恢复',complete:'确认结果'};
  const scopeTemplates={availability:'空闲时段',availability_query:'可用时间查询'};
  const fieldLabels={template:'模板',period:'时间范围',slot:'可用时段'};
  const fieldValues={...scopeTemplates,weekend:'周末',weekday:'工作日',sat_am:'周六上午',sat_pm:'周六下午',
    sun_am:'周日上午',sun_pm:'周日下午',unavailable:'没有可用时段'};
  const subscriptionFields={status:'任务状态',revision:'任务版本',event:'进展事件'};
  const subscriptionStatuses={pending_approval:'待批准分享',pending_execution:'待接受订阅',dispatched:'订阅中',completed:'订阅已结束'};
  function subscriptionTerm(seconds) {
    for(const [size,unit] of [[86400,'天'],[3600,'小时'],[60,'分钟']]){
      if(seconds%size===0)return (seconds/size)+' '+unit;
    }
    return seconds+' 秒';
  }
  function subscriptionPlan(item) {
    const plan=item.content;
    if(!plan)return '';
    const expiry=new Date(item.expires_at).toLocaleString('zh-CN',{hour12:false});
    return '<dl class="native-fields">'+fact('共享字段',plan.fields.map(f=>subscriptionFields[f]).join('、'))+
      fact('更新上限','最多 '+plan.max_updates+' 次')+fact('有效期',subscriptionTerm(plan.ttl_seconds)+'，至 '+expiry)+
      fact('关联任务',plan.task_id)+'</dl>';
  }
  function subscriptionUpdates(item) {
    const updates=item.result.updates;
    if(!updates.length)return '<p class="native-hint">尚无已共享的进展</p>';
    return '<ol class="native-updates">'+updates.map(update=>'<li><dl class="native-fields">'+
      (item.content?.fields||[]).filter(key=>Object.hasOwn(update,key)).map(key=>{
        const val=update[key];
        const display=key==='event'?(events[val]||val):key==='status'?(states[val]||val):val;
        return fact(subscriptionFields[key],display);
      }).join('')+'</dl></li>').join('')+'</ol>';
  }
  function nativeActionLabel(action,record) {
    if(record?.kind==='subscribe'&&action==='once')return record.direction==='outgoing'?'批准分享进展':'接受进展订阅';
    return nativeActions[action];
  }
  function nativeStatus(status,kind) {
    const tone=['pending_approval','pending_execution','result_available'].includes(status)?'sand':
      ['completed','active','dispatched'].includes(status)?'mint':'';
    return badge((kind==='subscribe'&&subscriptionStatuses[status])||nativeStatuses[status]||status,tone);
  }
  function payloadValue(value) {
    if(typeof value==='string')return value;
    return JSON.stringify(value,null,2);
  }
  function nativePayload(content,template) {
    if(content==null)return '';
    if(typeof content==='object'&&template&&Object.hasOwn(scopeTemplates,template)){
      return '<dl class="native-fields">'+Object.entries(content).map(([key,value])=>{
        const display=typeof value==='string' && Object.hasOwn(fieldLabels,key) && Object.hasOwn(fieldValues,value)?fieldValues[value]:payloadValue(value);
        return fact(Object.hasOwn(fieldLabels,key)?fieldLabels[key]:key,display);
      }).join('')+'</dl>';
    }
    return '<pre class="native-payload">'+h(payloadValue(content))+'</pre>';
  }
  function nativeButton(action,record,index,isGrant=false) {
    if(!Object.hasOwn(nativeActions,action))return '';
    const primary=index===0&&['once','complete','resume'].includes(action);
    return btn('relay-native-action',nativeActionLabel(action,record),'','btn small '+(primary?'primary':'secondary'),
      'data-handle="'+h(record.handle)+'" data-operation="'+h(action)+'"'+(isGrant?' data-grant="true"':''));
  }
  function nativeRowLink(handle,label) {
    return link('/relay?handle='+enc(handle),label,'next','text native-link');
  }
  const usageMetrics=[
    ['launches','启动次数','次'],['model_responses','有用量记录的响应回合','次'],['tool_calls','MCP 工具调用','次'],
    ['input_tokens','输入 Token',''],['cached_input_tokens','缓存输入 Token',''],['output_tokens','输出 Token',''],
    ['duration_ms','耗时','毫秒'],['response_bytes','MCP 结果大小','字节'],['retries','重试','次'],
    ['cost_usd_micros','费用','USD']
  ];
  const usageNumber=new Intl.NumberFormat('zh-CN');
  const dollar=new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:6});
  function usageFacts(metrics) {
    return usageMetrics.map(([key,label,unit])=>{
      const value=metrics[key];
      let display=unit==='USD'?'未计价':'未计量';
      if(value!=null)display=unit==='USD'?dollar.format(value/1e6)+' USD':usageNumber.format(value)+(unit?' '+unit:'');
      return fact(label,display);
    }).join('');
  }
  function activityHtml(activity) {
    const events=activity.events.map(e=>{
      const record=nativeView.items.find(r=>r.handle===e.handle);
      const target=e.handle===activity.handle?'当前记录':record?(nativeKinds[record.kind]||record.kind):'关联记录';
      const ref=e.handle!==activity.handle&&record?nativeRowLink(e.handle,target):h(target);
      const label=nativeActionLabel(e.action,record)||({cancel:'取消',approve_execution:'批准执行'})[e.action]||e.action;
      return '<li><strong>'+h(label)+'</strong><span>'+ref+' · 第 '+h(e.revision)+' 版</span>'+
        '<time datetime="'+h(e.created_at)+'">'+h(dt(e.created_at))+'</time></li>';
    }).join('');
    const reports=activity.usage.map(report=>'<details class="native-report"><summary>'+h(report.actor_name)+
      '<time datetime="'+h(report.created_at)+'">'+h(dt(report.created_at))+'</time></summary>'+
      '<dl class="native-meter">'+usageFacts(report.metrics)+'</dl></details>').join('');
    return '<section><h3>服务端操作记录</h3>'+(events?'<ol class="native-operations">'+events+'</ol>':'<p class="native-hint">暂无操作记录</p>')+
      '</section><section><h3>用量合计 <small>Runner 自报</small></h3><dl class="native-meter">'+usageFacts(activity.totals)+'</dl>'+
      (reports?'<h4>上报明细</h4>'+reports:'<p class="native-hint">暂无上报明细</p>')+'</section>';
  }
  async function loadActivity(box) {
    const output=box.querySelector('.native-activity-body'), handle=box.dataset.activity;
    const ticket=Symbol();
    box.activityTicket=ticket;
    if(!box.open){output.replaceChildren();delete box.activityMarkup;return;}
    if(!output.firstChild)output.textContent='正在读取活动…';
    const current=()=>box.isConnected&&box.open&&box.activityTicket===ticket&&handle===nativeHandle;
    try {
      const value=await api('/relay/native/activity?handle='+enc(handle));
      if(!current())return;
      if(value.handle!==handle||!Array.isArray(value.events)||!Array.isArray(value.usage)||!value.totals)throw new Error('服务返回的活动记录不完整。');
      const markup=activityHtml(value);
      if(box.activityMarkup!==markup){
        output.innerHTML=markup;box.activityMarkup=markup;
      }
    } catch(error) {
      if(!current())return;
      delete box.activityMarkup;output.textContent=error.message;
    }
  }
  function nativeItem(item) {
    const outgoing=item.direction==='outgoing';
    const peer=item.peer_name||'联系人', receiver=outgoing?peer:'我';
    const dir=outgoing?'发给 '+peer:'来自 '+peer;
    const kind=nativeKinds[item.kind]||item.kind;
    const subscription=item.kind==='subscribe';
    const controls=['once','scope','complete','resume','pause','deny','revoke']
      .filter(action=>item.actions?.includes(action)).map((action,i)=>nativeButton(action,item,i)).join('');
    const scope=scopeTemplates[item.scope_template];
    const reply=item.result_handle && nativeView.items.find(r=>r.handle===item.result_handle);
    const trace=fact('请求编号',item.handle)+fact('请求版本',item.revision)+fact('事件编号',item.event_id)+fact('发起助手',item.actor_name)+
      fact('助手编号',item.actor_id)+fact('联系人编号',item.peer_id)+fact('连接编号',item.connection_id)+
      fact('创建时间',item.created_at?dt(item.created_at):'')+fact('送达时间',item.delivered_at?dt(item.delivered_at):'')+
      fact('到期时间',item.expires_at?dt(item.expires_at):'')+fact('授权编号',item.grant_handle)+fact('内容摘要',item.digest)+
      fact('原始字段',item.content&&typeof item.content==='object'?payloadValue(item.content):null);
    const association=(item.parent_handle?nativeRowLink(item.parent_handle,'查看原请求'):'')+
      (item.result_handle?nativeRowLink(item.result_handle,'查看回复记录'):'');
    return '<article class="native-detail" aria-label="协作详情"><header><div class="native-meta">'+nativeStatus(item.status,item.kind)+
      '<span>'+h(kind)+' · '+h(dir)+'</span></div><h2>'+h(item.purpose)+'</h2></header>'+
      (item.waiting_reason?'<p class="native-wait">'+icon('clock')+'<span>'+h(item.waiting_reason)+'</span></p>':'')+
      '<dl class="native-parties">'+fact('发起助手',item.actor_name)+fact('接收方',receiver)+'</dl>'+
      (item.content==null?'':'<section class="native-content"><h3>'+h(subscription?'订阅范围':item.status==='pending_approval'&&outgoing?'待共享内容':item.kind==='reply'?'回复内容':'请求内容')+'</h3>'+
        (subscription?subscriptionPlan(item):nativePayload(item.content,item.scope_template))+'</section>')+
      (item.result==null?'':'<section class="native-result"><h3>'+icon(subscription?'relay':'check')+(subscription?'已共享进展':'协作结果')+'</h3>'+
        (subscription?subscriptionUpdates(item):nativePayload(item.result,reply?.scope_template))+
        (reply?.actor_name?'<p class="native-hint">回复来自 '+h(reply.actor_name)+'</p>':'')+'</section>')+
      (controls?'<div class="native-controls">'+controls+'</div>':'')+
      (item.actions?.includes('scope')&&scope?'<p class="native-hint">可限定授权给此对象，范围为「'+h(scope)+'」及当前用途。</p>':'')+
      (!subscription&&item.status==='pending_approval'&&item.actions?.includes('once')&&!scope?'<p class="native-hint">这份内容需逐次批准。要删减内容，请拒绝本次请求，再让助手重新提交。</p>':'')+
      association+'<details class="native-trace"><summary>请求记录</summary><dl>'+trace+'</dl></details>'+
      '<details class="native-activity" data-activity="'+h(item.handle)+'"><summary>操作记录与用量</summary>'+
      '<div class="native-activity-body"></div></details></article>';
  }
  function nativeGrants(grants) {
    if(!grants.length)return '';
    return '<section class="native-grants"><h2>持续授权</h2>'+grants.map(g=>
      '<article><div class="native-grant-head"><strong>'+h(g.purpose)+'</strong>'+nativeStatus(g.status)+'</div>'+
      '<p>'+h(g.peer_name)+' · '+h(scopeTemplates[g.template]||g.template)+'</p><dl class="native-fields">'+
      fact('已使用',g.uses+' / '+g.max_uses+' 次')+fact('有效至',dt(g.expires_at))+'</dl>'+
      '<div class="native-controls">'+(g.actions||[]).map((a,i)=>nativeButton(a,g,i,true)).join('')+'</div></article>').join('')+'</section>';
  }
  function drawNative() {
    const body=document.getElementById('relay-native-body');
    if(!body)return;
    const status=document.getElementById('relay-native-feedback');
    status.textContent=nativeMessage;
    if(!nativeView){body.innerHTML='<p class="native-loading" role="status">正在读取协作…</p>';return;}
    const {items,grants}=nativeView;
    if(!nativeHandle)nativeHandle=(items.find(r=>r.actions?.includes('once'))||items[0])?.handle;
    const item=items.find(r=>r.handle===nativeHandle);
    const record=nativeChoice&&(nativeChoice.grant?grants:items).find(r=>r.handle===nativeChoice.handle);
    if(nativeChoice&&(!record||record.revision!==nativeChoice.revision||record.digest!==nativeChoice.digest||!record.actions?.includes(nativeChoice.action))){
      if(!nativeSending&&dialog.querySelector('.native-confirm')){
        closeModal(); status.textContent=nativeMessage='记录已更新，请查看当前内容后再操作。';
      }
      nativeChoice=null;
    }
    const key=JSON.stringify([nativeView,nativeHandle]);
    if(body.nativeRenderKey===key&&body.firstElementChild)return;
    const keepTrace=body.dataset.handle===nativeHandle && body.querySelector('.native-trace')?.open;
    const keepActivity=body.dataset.handle===nativeHandle&&body.querySelector('.native-activity[open]');
    body.nativeRenderKey=key;body.dataset.handle=nativeHandle||'';
    const title='<h2>协作记录 <small>'+h(items.length)+'</small></h2>';
    const optionName=r=>r.purpose+' · '+(nativeKinds[r.kind]||r.kind)+' · '+r.peer_name;
    const rows=items.map(r=>'<button type="button" class="native-row" data-action="relay-native-select" data-handle="'+h(r.handle)+
      '" aria-pressed="'+(r.handle===nativeHandle)+'"><strong>'+h(r.purpose)+'</strong><small>'+h(r.peer_name)+' · '+h(nativeKinds[r.kind]||r.kind)+
      '</small>'+nativeStatus(r.status,r.kind)+'</button>').join('');
    const list=items.length?'<aside class="native-list" aria-label="选择协作记录">'+title+rows+'</aside>'+
      '<label class="native-picker">协作记录<select id="native-picker">'+(!item?'<option selected disabled>选择记录</option>':'')+
      items.map(r=>'<option value="'+h(r.handle)+'"'+(r.handle===nativeHandle?' selected':'')+'>'+h(optionName(r))+'</option>').join('')+'</select></label>':'';
    const empty=nativeHandle?plainEmpty('lock','无法查看此协作','当前账号无权查看，或记录已失效。'):
      plainEmpty('relay','暂无协作记录','助手发起协作后，可在这里查看请求、审批和结果。');
    body.innerHTML='<div class="native-layout'+(items.length?'':' native-single')+'">'+list+(item?nativeItem(item):empty)+'</div>'+nativeGrants(grants);
    if(keepTrace&&item)body.querySelector('.native-trace').open=true;
    if(keepActivity&&item)body.querySelector('.native-activity').replaceWith(keepActivity);
  }
  function pickNative(handle) {
    if(!nativeView?.items.some(r=>r.handle===handle))return;
    nativeHandle=handle;nativeMessage='';
    history.replaceState(null,'',location.pathname+location.search+'#/relay?handle='+enc(handle));
    drawNative();
  }
  function chooseNative(el) {
    if(nativeSending)return;
    const {handle,operation:action}=el.dataset, grant=el.hasAttribute('data-grant');
    const record=(grant?nativeView?.grants:nativeView?.items)?.find(r=>r.handle===handle);
    if(!record?.actions?.includes(action))return;
    const label=nativeActionLabel(action,record);
    nativeChoice={handle,action,grant,revision:record.revision,digest:record.digest,label};
    const consequences={
      once:record.status==='pending_execution'?'允许助手执行这项请求一次。':'确认后会向对方发送本次预览的内容。',
      scope:'首次发送计入额度。期限内，相同对象、用途和模板的请求可在剩余次数内直接发送。',
      deny:'拒绝后，本次请求将停止。',revoke:'撤销后，后续使用将停止。对方可能已经保存先前收到的内容。',
      pause:'暂停后，后续操作将等待恢复。',resume:'恢复后可继续在当前授权范围内处理。',complete:'确认后，这条请求将记为已完成。'
    };
    const fields=action==='scope'?'<div class="native-limits"><label class="field"><span>最多使用次数</span>'+
      '<input type="number" name="max_uses" min="1" max="100" value="8" required></label><div class="field"><label for="native-duration">有效时长</label>'+
      '<div class="native-duration"><input type="number" id="native-duration" name="duration" min="1" max="30" value="7" required>'+
      '<select name="unit" aria-label="时长单位"><option value="86400">天</option><option value="3600">小时</option>'+
      '<option value="60">分钟</option><option value="1">秒</option></select></div></div></div>':'';
    const subscription=record.kind==='subscribe'&&action==='once';
    if(subscription)consequences.once='双方同意后，在上述有效期内自动分享最多 '+record.content.max_updates+' 次进展。任一方可撤销订阅。';
    const preview=subscription?subscriptionPlan(record):!grant&&['scope','once'].includes(action)?nativePayload(record.content,record.scope_template):'';
    const permittedValues=action==='scope'&&record.scope_template==='availability'?'周六上午、周六下午、周日上午、周日下午或没有可用时段':
      action==='scope'&&record.scope_template==='availability_query'?'周末或工作日':'';
    modal(label,'<form class="native-confirm"><strong>'+h(record.purpose)+'</strong><p class="native-confirm-peer">'+
      h((record.direction==='incoming'?'来自 ':'发给 ')+record.peer_name)+(action==='scope'?' · '+h(scopeTemplates[record.scope_template]||record.scope_template):'')+
      '</p>'+preview+'<p>'+h(consequences[action])+'</p>'+(permittedValues?'<p>允许的取值包括'+h(permittedValues)+'。</p>':'')+fields+errorLine+'<div class="dialog-foot">'+
      btn('close','返回','','btn secondary')+submit('确认'+(action==='complete'?'完成':label),'','primary')+'</div></form>');
  }
  async function commitNative(form) {
    const choice=nativeChoice;
    if(!choice||nativeSending)return;
    const n=state.version, body={handle:choice.handle,action:choice.action,revision:choice.revision};
    if(choice.digest)body.digest=choice.digest;
    if(choice.action==='scope'){
      body.max_uses=form.elements.max_uses.valueAsNumber;body.ttl_seconds=form.elements.duration.valueAsNumber*Number(form.elements.unit.value);
    }
    nativeSending=choice;
    form.querySelectorAll('input,select,button').forEach(el=>el.disabled=true);
    let message, failed=false;
    try {
      await api('/relay/native/decision','POST',body);
      message='已记录「'+choice.label+'」。';
    } catch(error) {message=error.message;failed=true;}
    if(!valid(n)||nativeSending!==choice)return;
    nativeSending=null;nativeChoice=null;nativeMessage=message;
    if(form.isConnected)closeModal();
    await sync(n,true);
    const feedback=document.getElementById('relay-native-feedback');
    if(valid(n)&&feedback&&section==='native'){
      feedback.textContent=message;
      feedback.classList.toggle('native-error',failed);
      if(failed)feedback.focus();
    }
  }
  document.addEventListener('change',e=>{
    if(e.target.matches('.native-confirm select[name="unit"]'))e.target.form.elements.duration.max=String(2592000/Number(e.target.value));
  });
  document.addEventListener('submit',e=>{
    if(e.target.matches('form.native-confirm')){e.preventDefault();commitNative(e.target);}
  });
  function draw(force=false) {
    const surface=document.getElementById('relay-surface'); if(!surface)return;
    updateSection('relay-tabs',tabs()); updateSection('relay-helper',helper());
    const kind=section==='messages'?(data.connections.length?'messages':'zero'):section;
    const setup=String(Boolean(data.agent?.active));
    if(force || surface.dataset.kind!==kind || (kind==='zero' && surface.dataset.setup!==setup)) {
      surface.dataset.kind=kind;surface.dataset.setup=setup;
      if(kind==='native')surface.innerHTML='<section class="relay-native" aria-label="协作工作台"><p id="relay-native-feedback" role="status" tabindex="-1"></p><div id="relay-native-body"></div></section>';
      if(kind==='tasks')surface.innerHTML='<section class="relay-task-sheet"><header><h2>委托任务</h2></header><div id="relay-task-list"></div></section>';
      if(kind==='zero')surface.innerHTML='<section class="relay-zero">'+plainEmpty('relay','还没有联系人',
        data.agent?.active?'请自己的助手发出连接邀请。对方接受后，你们就可以收发消息。':'先接入自己的助手，再邀请对方建立连接。',
        data.agent?.active?inviteButton():link('/connect','接入助手','link','btn primary'))+'</section>';
      if(kind==='messages')surface.innerHTML='<div class="relay-grid"><aside class="relay-contacts"><header><h2>联系人</h2>'+
        inviteButton()+'</header><div id="relay-contacts"></div></aside><div class="relay-mobile-peer"><label>联系人<select id="relay-select"></select></label>'+
        inviteButton()+'</div><section id="relay-thread" class="relay-thread" aria-label="当前会话"></section></div>';
    }
    if(kind==='native'){drawNative();return;}
    if(kind==='tasks'){updateSection('relay-task-list',taskRows());return;}
    if(kind!=='messages')return;
    updateSection('relay-contacts',contactRows());
    updateSection('relay-select',mobilePeers());
    const select=document.getElementById('relay-select');select.value=current()?.id||'';
    const c=current(), thread=document.getElementById('relay-thread');
    const key=JSON.stringify([c?.id,c?.peer_id,c?.alias,c?.revoked_at,c?.peer_agent,c?.peer_platform]);
    const changed=thread.dataset.key!==key;
    if(changed){thread.dataset.key=key;thread.innerHTML=conversation();}
    messageLog(changed);
  }
  function start(n) { draw(true);sync(n); }
  function clearDetail() {
    if(activeDetail())closeModal();
    openedTask=null; detailRevision=null; detailView=null; pendingCommand=null; taskRequest++;
  }
  async function sync(n,manual=false) {
    if(!valid(n))return;
    clearTimeout(pollTimer);
    const ticket=++request, bound=selected;
    try {
      if(document.hidden&&!manual)return;
      if(section==='native'){
        const value=await api('/relay/native');
        if(!valid(n)||ticket!==request)return;
        if(!Array.isArray(value.items)||!Array.isArray(value.grants))throw new Error('服务返回的协作记录不完整。');
        nativeView=value;
        document.getElementById('relay-error').textContent='';
        drawNative();
        const activity=document.querySelector('.native-activity[open]');
        if(activity)await loadActivity(activity);
        return;
      }
      const view=await api('/relay'+(section==='messages'&&bound?'?connection_id='+enc(bound):''));
      if(!valid(n)||ticket!==request)return;
      data=view; loadedFor=bound;
      if(!selected)selected=data.connections.find(c=>!c.revoked_at)?.id || data.connections[0]?.id;
      draw();
      const err=document.getElementById('relay-error');err.textContent='';
      if(activeDetail()){
        const task=data.tasks.find(t=>t.id===openedTask);
        if(!task){clearDetail();note('此任务已不在当前授权范围内');}
        else await detail(task.id);
      }

    } catch(e) {
      if(!valid(n)||ticket!==request)return;
      if(e.status===401){resetSession();go('/login?next=%2Frelay');return;}
      if(section==='native'){
        nativeView=null; nativeChoice=null;
        if(dialog.querySelector('.native-confirm'))closeModal();
        const body=document.getElementById('relay-native-body');
        if(body){delete body.nativeRenderKey; body.replaceChildren();}
      }
      document.getElementById('relay-error').textContent='刷新失败：'+e.message;
    } finally {
      if(valid(n)&&ticket===request)pollTimer=setTimeout(()=>sync(n),5500);
    }
  }
  function pick(id) {
    if(selected===id || !data.connections.some(c=>c.id===id))return;
    selected=id;loadedFor=null;draw();sync(state.version,true);
  }
  function notice(message,clock,receipt,tasks=[]) {
    let body=message.body, target;
    try {
      const record=JSON.parse(body);
      if(record && Number.isInteger(record.revision) && typeof record.action==='string'){
        target=tasks.find(t=>t.id===record.task_id);
        const title=target?.title;
        body=(title?title+' · ':'')+(events[record.action]||record.action)+' · 第 '+record.revision+' 版';
      }
    } catch { /* Older notices can contain plain text. */ }
    return '<article class="relay-notice"><strong>'+icon('plan')+'任务通知</strong><p>'+h(body)+'</p><small>'+
      h(clock)+' · '+h(receipt)+'</small>'+(target?btn('relay-task','查看任务','next','text','data-id="'+h(target.id)+'"'):'')+'</article>';
  }
  function receiptText(m,out) {
    const stages=['已保存',m.read_at?(out?'对方助手已读':'我的助手已读')+' '+dt(m.read_at):'暂无已读回执'];
    stages.push(m.processed_at?'已处理 '+dt(m.processed_at):'暂无处理回执');
    return stages.join(' · ');
  }
  function person(id) {
    if(!id)return '未知';
    if(id===state.me.id)return state.me.name;
    const peer=data.connections.find(c=>c.peer_id===id);
    return peer?contactName(peer):id;
  }
  function fact(label,value) {
    return value==null||value===''?'':'<div><dt>'+h(label)+'</dt><dd>'+h(value)+'</dd></div>';
  }
  function artifactList(artifacts) {
    if(!artifacts.length)return '<p class="meta">尚未提交成果</p>';
    return artifacts.map(a=>'<details class="relay-artifact" data-artifact="'+h(a.id)+'"><summary>'+icon('book')+
      '<span>'+h(a.name)+'</span><small>第 '+h(a.revision)+' 版</small></summary><div>'+
      h(a.media_type)+' · '+h(a.size_bytes)+' 字节<pre aria-label="成果正文"></pre><p>SHA-256</p><code>'+h(a.sha256)+'</code></div></details>').join('');
  }
  function timeline(records,artifacts) {
    const rows=[...records].reverse().map(e=>{
      const kind=e.action||e.kind, file=artifacts.find(a=>a.id===e.artifact_id);
      const when=e.timestamp, actor=e.actor_name||person(e.actor_id);
      const audit=fact('事件编号',e.id)+fact('任务编号',e.task_id)+fact('操作者编号',e.actor_id)+
        fact('操作来源',actorKinds[e.actor_type]||actorKinds.unknown)+fact('记录时间',when)+
        fact('事件状态',states[e.status]||e.status)+fact('前序事件',e.causation_id)+
        fact('服务端请求',e.broker_request_id)+fact('调用入口',e.broker_operation)+
        fact('工具调用',e.tool_call_id)+fact('成果编号',e.artifact_id)+fact('诊断',reasons[e.diagnostic]||e.diagnostic);
      const notices=(e.message_ids||[]).map(id=>'<details class="relay-related" data-message="'+h(id)+'"><summary>关联通知与回执</summary>'+
        '<dl aria-live="polite"></dl></details>').join('');
      return '<li><b>V'+h(e.revision)+'</b><div class="relay-event"><strong>'+h(events[kind]||kind)+'</strong>'+
        '<small>'+h(actor)+(when?' · '+h(dt(when)):'')+'</small>'+(e.note?'<p>'+h(reasons[e.note]||e.note)+'</p>':'')+
        (file?btn('relay-open-file',file.name+' · 第 '+file.revision+' 版','book','text','data-id="'+h(file.id)+'"'):'')+
        notices+'<details data-audit="'+h(e.id||e.revision)+'"><summary>审查记录</summary><dl>'+audit+'</dl></details></div></li>';
    });
    return '<ol class="relay-events">'+rows.join('')+'</ol>';
  }
  function availableCommands(view) {
    return Object.keys(commands).filter(a=>view.available_actions?.includes(a));
  }
  function commandLabel(key,view=detailView) {
    return key==='handoff'&&view.task.status==='revoked'?'重新授权或改派':commands[key];
  }
  function commandBar(view) {
    return availableCommands(view).map((key,i)=>btn('relay-command',commandLabel(key,view),'',
      'btn small '+(i===0?'primary':'secondary'),'data-command="'+h(key)+'"')).join('');
  }
  function taskBody(view) {
    const {task:t,artifacts,events:history}=view;
    const commandButtons=commandBar(view);
    const next=view.next_action;
    const wait=view.wait_reason, latest=history.at(-1);
    const confirmed=t.status==='completed'&&artifacts.find(a=>a.id===latest?.artifact_id);
    const rejection=t.status==='rejected'&&history.findLast(e=>e.kind==='rejected');
    const facts=fact('委托人',person(t.owner_id))+fact('执行人',person(t.recipient_id))+fact('审查人',person(t.owner_id));
    const policies={results_exceptions:'仅结果与异常',milestones:'关键里程碑',on_demand:'按需汇总'};
    const contract=fact('任务说明',t.description)+fact('约束',t.constraints)+fact('验收标准',t.acceptance_criteria)+
      fact('汇报策略',policies[t.report_policy])+fact('运行轮数',t.max_rounds==null?null:t.rounds_used+' / '+t.max_rounds)+
      fact('重试次数',t.max_retries==null?null:t.retries_used+' / '+t.max_retries)+fact('时长上限',t.max_runtime_seconds==null?null:t.max_runtime_seconds+' 秒')+
      fact('触发方式',view.trigger_mode||'未知')+fact('核验范围',view.verified_scope)+fact('任务编号',t.id);
    return '<div data-relay-detail class="relay-detail"><section class="relay-summary" aria-label="当前状态">'+
      '<div class="relay-detail-meta">'+badgeStatus(t.status)+'<span>第 '+h(t.revision)+' 版 · '+h(dt(t.updated_at))+'</span></div>'+
      '<dl class="relay-next">'+fact('下一步',nextActions[next]||next||(['completed','cancelled','canceled'].includes(t.status)?'任务已结束':'等待下一步记录'))+
      fact('负责人',view.next_actor_id?person(view.next_actor_id):null)+fact('等待原因',reasons[wait]||wait)+
      fact('拒绝原因',rejection?.note)+fact('待解决',t.pending_issue!==wait?t.pending_issue:null)+
      (confirmed?fact('验收成果',confirmed.name+' · 第 '+confirmed.revision+' 版'):'')+'</dl>'+
      '<dl class="relay-people">'+facts+'</dl></section>'+
      (commandButtons?'<div class="relay-controls" aria-label="任务操作">'+commandButtons+'</div>':'')+
      '<div data-relay-command-box></div><p data-relay-feedback role="status"></p>'+
      '<details class="relay-contract" data-audit="contract"><summary>任务说明与授权</summary><dl>'+contract+'</dl></details>'+
      '<section aria-label="成果"><h3>成果</h3>'+artifactList(artifacts)+'</section>'+
      '<section aria-label="任务时间线"><h3>任务时间线</h3>'+timeline(history,artifacts)+'</section></div>';
  }
  function feedback(message) {
    const status=dialog.querySelector('[data-relay-feedback]');
    if(status)status.textContent=message;
  }
  function closeCommand() {
    pendingCommand=null;
    dialog.querySelector('[data-relay-command-box]')?.replaceChildren();
  }
  function chooseCommand(key) {
    if(!detailView||sendingTask===openedTask||!availableCommands(detailView).includes(key))return;
    const t=detailView.task;
    const file=detailView.artifacts.find(a=>a.id===t.latest_artifact_id);
    const delivery=file?'《'+file.name+'》第 '+file.revision+' 版':'本轮提交的成果';
    const descriptions={approve:'确认后，'+delivery+'将记为已验收。',reject:'说明退回原因。执行人需重新接单、修改并提交本轮成果。',
      nudge:'向执行人发送一次提醒。每项任务最多 3 次，间隔至少 60 秒。',pause:'暂停后，需恢复任务才能继续执行。',resume:'恢复后，运行轮数、重试次数和计时将重新开始。',
      cancel:'取消后，当前执行将终止。',handoff:'确认后，新执行人将接手任务，原执行人的访问权限将撤回。'};
    const candidates=data.connections.filter(c=>!c.revoked_at&&(c.id!==t.connection_id||t.status==='revoked'));
    const select='<label class="field"><span>新执行人</span><select name="connection_id" required><option value="">'+
      (candidates.length?'选择联系人':'暂无可改派的联系人')+'</option>'+
      candidates.map(c=>'<option value="'+h(c.id)+'" data-peer="'+h(c.peer_id)+'">'+h(contactName(c))+'</option>').join('')+'</select></label>';
    const box=dialog.querySelector('[data-relay-command-box]');
    pendingCommand={key,id:t.id,revision:t.revision};
    feedback('');
    box.innerHTML='<form class="relay-command-form"><strong>'+h(commandLabel(key))+'</strong><p>'+h(descriptions[key])+'</p>'+
      (key==='handoff'?select:'')+(['reject','pause','handoff','cancel'].includes(key)?
      '<label class="field"><span>'+ (key==='reject'?'拒绝原因':'原因（选填）')+'</span><textarea name="note" rows="2" maxlength="2000"'+(key==='reject'?' required':'')+'></textarea></label>':'')+
      '<div class="actions"><button type="submit" class="btn '+(key==='cancel'?'destructive':'primary')+'"'+
      (key==='handoff'&&!candidates.length?' disabled':'')+'>确认'+h(commandLabel(key))+'</button>'+
      btn('relay-back','返回','','btn secondary')+'</div></form>';
    box.querySelector('select,textarea,button[type="submit"]').focus({preventScroll:true});
    box.scrollIntoView({block:'nearest'});
  }
  async function commitCommand(form) {
    const choice=pendingCommand;
    if(!choice||sendingTask===choice.id||!activeDetail()||openedTask!==choice.id||detailRevision!==choice.revision)return;
    const params={action:choice.key,revision:choice.revision};
    if(form.elements.note?.value.trim())params.note=form.elements.note.value.trim();
    if(choice.key==='handoff'){
      const option=form.elements.connection_id.selectedOptions[0];
      if(!option?.dataset.peer)return;
      params.connection_id=option.value;params.expected_recipient_id=option.dataset.peer;
    }
    const n=state.version, sameTask=()=>valid(n)&&openedTask===choice.id&&activeDetail();
    sendingTask=choice.id;
    form.querySelectorAll('button,textarea,select').forEach(el=>el.disabled=true);
    let message;
    try {
      await api('/relay/tasks/'+enc(choice.id)+'/actions','POST',params);
      message='已记录：'+commands[choice.key];
    } catch(e) {
      message=e.message;
    } finally {
      if(sendingTask===choice.id)sendingTask=null;
    }
    if(!sameTask())return;
    closeCommand();
    await detail(choice.id);
    if(sameTask())feedback(message);
    if(valid(n))await sync(n,true);
  }
  document.addEventListener('submit',e=>{
    if(!e.target.matches('form.relay-command-form'))return;
    e.preventDefault();commitCommand(e.target).catch(error=>feedback(error.message));
  });
  async function detail(id) {
    const n=state.version, seq=++taskRequest, refreshing=Boolean(activeDetail()&&openedTask===id);
    openedTask=id;
    if(!refreshing){
      detailRevision=null;detailView=null;pendingCommand=null;
      modal(data.tasks.find(t=>t.id===id)?.title||'任务详情','<div data-relay-detail>正在读取任务…</div>');
    }
    try {
      const v=await api('/relay/tasks/'+enc(id));
      if(!valid(n)||seq!==taskRequest||!activeDetail())return;
      if(JSON.stringify(detailView)===JSON.stringify(v)){
        for(const box of dialog.querySelectorAll('details[data-message][open]'))if(!box.dataset.processed)loadNotice(box);
        return;
      }
      const key=d=>d.dataset.artifact||d.dataset.audit||d.dataset.message;
      const keep=new Set([...dialog.querySelectorAll('details[open]')].map(key));
      const scroll=dialog.scrollTop, changed=detailRevision!==v.task.revision;
      const oldBox=dialog.querySelector('[data-relay-command-box]');
      const remember=pendingCommand&&!changed&&availableCommands(v).includes(pendingCommand.key);
      const priorFeedback=dialog.querySelector('[data-relay-feedback]')?.textContent;
      dialog.querySelector('#dialog-title').textContent=v.task.title;
      dialog.querySelector('[data-relay-detail]').outerHTML=taskBody(v);
      dialog.querySelectorAll('details').forEach(d=>d.open=keep.has(key(d)));
      if(remember)dialog.querySelector('[data-relay-command-box]').replaceWith(oldBox);
      else if(pendingCommand){closeCommand();feedback('任务已更新，请查看当前版本后操作。');}
      else if(!changed&&priorFeedback)feedback(priorFeedback);
      dialog.scrollTop=scroll;detailRevision=v.task.revision;detailView=v;
    } catch(e) {
      if(!valid(n)||seq!==taskRequest||!activeDetail())return;
      if([401,403].includes(e.status)){clearDetail();note(e.message);return;}
      if(detailView)feedback('未能刷新任务：'+e.message);
      else dialog.querySelector('[data-relay-detail]').textContent=e.message;
    }
  }
  async function loadNotice(box) {
    if(!box.open||!box.isConnected||box.dataset.loading||!activeDetail())return;
    const output=box.querySelector('dl');
    box.dataset.loading='1';
    try {
      const m=await api('/messages/'+enc(box.dataset.message));
      if(!box.isConnected||!box.open||!activeDetail())return;
      output.innerHTML=fact('消息编号',m.id)+fact('已保存',dt(m.created_at))+
        fact('已读回执',m.read_at?dt(m.read_at):'暂无')+fact('处理回执',m.processed_at?'已处理 · '+dt(m.processed_at):'暂无');
      if(m.processed_at)box.dataset.processed='1';
    } catch(e) {
      if(box.isConnected&&box.open){output.textContent=e.message;delete box.dataset.processed;}
    } finally {delete box.dataset.loading;}
  }
  document.addEventListener('toggle',async e=>{
    const box=e.target;
    if(box.matches?.('.native-activity')){await loadActivity(box);return;}
    if(box.matches?.('details[data-message]')){
      if(box.open)await loadNotice(box);
      else {box.querySelector('dl').replaceChildren();delete box.dataset.processed;}
      return;
    }
    if(!box.matches?.('details.relay-artifact'))return;
    const output=box.querySelector('pre'), taskId=openedTask;
    const generation=Number(box.dataset.generation||0)+1;
    box.dataset.generation=generation;
    output.textContent='';
    if(!box.open||!activeDetail())return;
    output.textContent='正在读取正文…';
    const stillOpen=()=>box.isConnected && box.open && activeDetail() && taskId===openedTask &&
      Number(box.dataset.generation)===generation;
    try {
      const value=await api('/relay/tasks/'+enc(taskId)+'/artifacts/'+enc(box.dataset.artifact));
      if(stillOpen())output.textContent=value.content;
    } catch(error) {
      if(!stillOpen())return;
      if([401,403].includes(error.status)){
        clearDetail();note(error.message);sync(state.version);
      } else output.textContent=error.message;
    }
  },true);
  const invitation='请通过 AgentTogether 为我创建一个一次性连接邀请。先向我确认给对方保存的联系人别名，再把邀请链接发给我。';
  async function action(name,el) {
    if(name==='relay-refresh')return sync(state.version,true);
    if(name==='relay-native-select')return pickNative(el.dataset.handle);
    if(name==='relay-native-action')return chooseNative(el);
    if(name==='relay-peer')return pick(el.dataset.id);
    if(name==='relay-section'){
      if(section!==el.dataset.section){
        clearNative(); section=el.dataset.section;
        history.replaceState(null,'',location.pathname+location.search+'#/relay'+(section==='native'?'?view=native':''));
        document.getElementById('relay-error').textContent='';
        draw(true);sync(state.version,true);
      }
      return;
    }
    if(name==='relay-task')return detail(el.dataset.id);
    if(name==='relay-command')return chooseCommand(el.dataset.command);
    if(name==='relay-back')return closeCommand();
    if(name==='relay-open-file'){
      const file=[...dialog.querySelectorAll('details.relay-artifact')].find(box=>box.dataset.artifact===el.dataset.id);
      if(file){file.open=true;file.querySelector('summary').focus();file.scrollIntoView({block:'nearest'});}
      return;
    }
    if(name==='relay-invite'){
      modal('邀请联系人','<p>把这条指令发给自己的助手，取得一次性邀请链接后转给对方。对方接受后，联系人会出现在中继台。</p>'+
        '<p class="relay-prompt">'+h(invitation)+'</p><div class="actions">'+btn('relay-copy','复制邀请指令','copy','btn primary')+
        link('/connect','助手设置','link','text')+'</div>');
    }
    if(name==='relay-copy')await copy(invitation,'邀请指令');
  }
  async function send(form) {
    const c=current(), body=form.elements.body.value.trim(), {address,peer}=form.dataset;
    if(!body)throw new Error('请填写消息内容。');
    if(!c||c.id!==address||c.peer_id!==peer||c.revoked_at)throw new Error('收件连接已变更，请重新选择联系人。');
    const key=draftKey(address,peer), draft=drafts.get(key)||{};
    if(!draft.clientId||draft.sentBody!==body){
      draft.clientId=Array.from(crypto.getRandomValues(new Uint32Array(4)),v=>v.toString(16).padStart(8,'0')).join('');
      draft.sentBody=body;
    }
    draft.body=form.elements.body.value;drafts.set(key,draft);
    if(draft.sending)return;
    draft.sending=true;
    const n=state.version;
    try {
      await api('/relay/send','POST',{connection_id:address,expected_recipient_id:peer,client_id:draft.clientId,body});
      if(drafts.get(key)===draft && draft.body.trim()===body){
        drafts.delete(key);
        const active=document.querySelector('form[data-form="relay-send"]');
        if(active?.dataset.address===address&&active.dataset.peer===peer)active.elements.body.value='';
      }
      if(valid(n)){note('消息已发送');await sync(n);}
    } finally {draft.sending=false;}
  }
  document.addEventListener('change',e=>{if(e.target.id==='relay-select')pick(e.target.value);if(e.target.id==='native-picker')pickNative(e.target.value);});
  document.addEventListener('input',e=>{
    const form=e.target.closest('form[data-form="relay-send"]');
    if(form){const key=draftKey(form.dataset.address,form.dataset.peer), draft=drafts.get(key)||{};
      draft.body=e.target.value; drafts.set(key,draft);}
  });
  return {reset,page,start,action,send,notice,nativePayload,subscriptionPlan,subscriptionUpdates,
    nativeActionLabel,nativeStatuses,nativeKinds,scopeTemplates,states,events,nextActions,commands};
})();
