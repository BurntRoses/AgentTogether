'use strict';

const ProductDetail = (() => {
  const {a,href,g,control,status,heading,section,row,empty,when,models}=Product;
  const scopeName=k=>({'task:output_format':'本任务交付格式','task:decoder_calibration_v1':'本任务仪表标定'})[k]||Relay.scopeTemplates[k]||k||'仅限本次内容';
  const adapter=k=>({rest:'通用 REST',native:'原生协作'})[k]||k||'未记录';
  const platform=k=>({macos:'macOS',windows:'Windows','windows-wsl':'Windows · WSL',linux:'Linux'})[k]||k;
  const facts=entries=>'<dl class="p-facts">'+entries.filter(([,v])=>v!=null&&v!=='').map(([k,v])=>'<div><dt>'+h(k)+'</dt><dd>'+h(v)+'</dd></div>').join('')+'</dl>';
  const note=t=>'<p class="p-copy">'+h(t)+'</p>';
  function current(){
    const {id,page}=Product.ctx;
    switch(page){
      case 'approval':return models.object?.handle===id?models.object:null;
      case 'grant':return models.native?.grants.find(x=>x.handle===id);
      case 'task':return models.object?.task?.id===id?models.object.task:null;
      case 'agent':return models.agents?.agents.find(x=>x.id===id);
      case 'contact':return models.relay?.connections.find(x=>x.id===id);
    }
  }
  function payload(r){
    if(r.task_scope_preview)return note('仪表解码配置标定。双方分别核对自己的来源记录，按本任务的字段和轮次交换。');
    return r.content==null?note('当前可见范围内没有正文。'):
      r.kind==='subscribe'?Relay.subscriptionPlan(r):Relay.nativePayload(r.content,r.scope_template);
  }
  function actionLabel(op,r){
    if(op==='once')return r.status==='pending_execution'?'允许执行':'允许发送';
    if(op==='scope')return '限定范围批准';
    if(op==='complete')return '确认结果';
    return ({deny:'拒绝',revoke:'撤销授权',pause:'暂停',resume:'恢复',approve:'通过验收',reject:'退回修改',
      cancel:'取消任务',nudge:'提醒执行方',handoff:'改派'})[op]||op;
  }
  function actionBar(r,actions){
    const ops=['deny','once','scope','approve','reject','complete','pause','resume','handoff','nudge','cancel','revoke'].filter(k=>actions?.includes(k));
    if(!ops.length)return '';
    return '<div class="p-actions p-record-actions">'+ops.map(k=>control('decision',actionLabel(k,r),'', ['once','approve','complete','resume'].includes(k)?'p-btn primary':'p-btn',k)).join('')+'</div>';
  }
  function shownTab(options){
    const selected=Product.ctx.tab;
    return '<nav aria-label="协作详情" class="p-tabs">'+options.map(([v,l])=>'<button type="button" data-p="tab" data-key="'+v+'" aria-pressed="'+(selected===v)+'">'+l+'</button>').join('')+'</nav>';
  }
  function activity(r){
    const info=models.history;
    if(!info||info.handle!==r.handle)return empty('尚未取得操作记录');
    const lines=info.events.map(e=>'<li><strong>'+h(actionLabel(e.action,r))+'</strong><small>第 '+h(e.revision)+' 版 · '+h(when(e.created_at))+'</small></li>').join('');
    return section('操作轨迹',lines?'<ol class="p-timeline">'+lines+'</ol>':empty('尚无本人操作记录'))+
      section('运行用量',facts([['模型响应',info.totals.model_responses??'未计量'],['输入 Token',info.totals.input_tokens??'未计量'],['输出 Token',info.totals.output_tokens??'未计量'],['费用',info.totals.cost_usd_micros==null?'未计价':info.totals.cost_usd_micros/1e6+' USD']]));
  }
  function approval(r){
    const {me,compact,tab}=Product.ctx, outgoing=r.direction==='outgoing', target=outgoing?r.peer_name:me.name;
    const ask=r.actions.includes('once');
    const kind=Relay.nativeKinds[r.kind]||({clarification:'追问',clarification_answer:'补充答复'})[r.kind]||r.kind;
    
    let body=summary(r.purpose,ask?r.actor_name+' → '+target:kind+' · '+(outgoing?'发给 ':'来自 ')+r.peer_name,r.status);
    if(!compact)body+=shownTab([['overview','概览'],['history','轨迹'],['files','成果'],['access','权限']]);
    if(!compact&&tab==='history')return body+activity(r);
    const result=r.result==null?empty('暂无可查看的成果'):r.kind==='subscribe'?Relay.subscriptionUpdates(r):Relay.nativePayload(r.result);
    if(!compact&&tab==='files')return body+section('协作成果',result);
    if(!compact&&tab==='access')return body+section('本次共享范围',facts([['发起 Agent',r.actor_name],['接收方',target],['目的',r.purpose],['有效至',when(r.expires_at)],['审批版本',r.revision]]))+payload(r)+actionBar(r,r.actions);
    if(!ask)body+='<div class="p-next">'+g('clock')+'<div><strong>下一步</strong>'+note(r.waiting_reason)+'</div></div>';
    if(ask||r.content!=null)body+=section(ask?kind+'内容预览':'请求内容',payload(r)+facts([['有效至',when(r.task_scope_preview?.expires_at||r.expires_at)]]));
    if(r.result!=null)body+=section('协作成果',result);
    return body+actionBar(r,r.actions);
  }
  function summary(title,meta,s){return '<div class="p-detail-head">'+status(s,Product.ctx.page)+heading(title)+'<p class="p-meta">'+h(meta)+'</p></div>';}
  function task(r){
    const {compact,tab}=Product.ctx, d=models.object;
    const name=k=>k===Product.ctx.me.id?'我':(models.relay?.connections.find(c=>c.peer_id===k)?.alias||(k===r.recipient_id?'执行方':'委托方'));
    let body=summary(r.title,'委托方 '+name(r.owner_id)+' · 执行方 '+name(r.recipient_id)+' · '+when(r.updated_at),r.status);
    if(!compact)body+=shownTab([['overview','概览'],['history','轨迹'],['files','成果'],['access','权限']]);
    const artifacts=()=>d.artifacts.length?d.artifacts.map(f=>'<div class="p-artifact">'+g('file')+'<div><strong>'+h(f.name)+'</strong><small>'+h(f.media_type)+' · '+h(f.size_bytes)+' B</small></div>'+control('artifact','查看','','p-text',f.id)+'</div>').join(''):empty('执行方尚未提交成果');
    if(!compact&&tab==='files')return body+section('交付成果',artifacts());
    if(!compact&&tab==='access')return body+section('参与者与权限',facts([['委托方',name(r.owner_id)],['当前执行方',name(r.recipient_id)],['当前允许的操作',d.available_actions.map(k=>actionLabel(k,r)).join('、')||'仅查看'],['任务版本',r.revision]]));
    if(!compact&&tab==='history')return body+section('变更轨迹','<ol class="p-timeline">'+d.events.slice().reverse().map(e=>'<li><strong>'+h(Relay.events[e.kind]||e.kind)+'</strong>'+note(e.note||'')+'<small>'+h(e.actor_name||'未记录')+' · '+h(when(e.timestamp))+' · 第 '+h(e.revision)+' 版</small></li>').join('')+'</ol>')+
      section('运行记录',facts([['已用轮数',r.rounds_used+' / '+r.max_rounds],['已用重试',r.retries_used+' / '+r.max_retries]]));
    if(d.wait_reason)body+='<div class="p-next">'+g('clock')+'<div><strong>'+h(d.wait_reason)+'</strong>'+note([d.next_actor_id?name(d.next_actor_id):'',Relay.nextActions[d.next_action]||d.next_action].filter(Boolean).join(' · '))+'</div></div>';
    if(r.description||r.acceptance_criteria||r.constraints)body+=section('任务要求',note(r.description||'')+facts([['验收条件',r.acceptance_criteria],['限制条件',r.constraints]]));
    if(d.artifacts.length)body+=section('交付成果',artifacts());
    return body+actionBar(r,compact?d.available_actions.filter(k=>k!=='handoff'):d.available_actions);
  }
  function grant(r){
    return summary(r.purpose,scopeName(r.template),r.status)+section('已授权范围',facts([['对象',r.peer_name],['方向','由我授权'],['允许内容',scopeName(r.template)],['使用次数',r.uses+' / '+r.max_uses],['有效至',when(r.expires_at)]]))+
      (r.source?section('本人批准的来源记录',facts([['仪表型号',r.source.model],['倍率',r.source.multiplier],['缺测码',r.source.sentinels.join('、')]])):'')+
      (r.task_handle?a(href('approval',r.task_handle),'查看关联任务','upRight','p-text'):'')+actionBar(r,r.actions);
  }
  function contact(c){
    const rs=Product.rows().filter(r=>r.personId===c.peer_id);
    const grants=(models.native?.grants||[]).filter(g=>g.connection_id===c.id&&g.status==='active');
    return summary(c.alias||c.peer_name,c.peer_name,c.revoked_at?'revoked':'connected')+
      section('连接范围',facts([['对方 Agent',c.peer_agent||'尚无登记信息'],['接收方式','双方可发起协作请求'],['我已授予的持续访问',grants.map(g=>g.purpose).join('、')||'无']]))+
      section('最近协作',rs.length?rs.slice(0,6).map(r=>Product.recordRow(r)).join(''):empty('暂无共同协作'))+
      (c.revoked_at?'':control('disconnect','断开连接','','p-btn'));
  }
  function agent(x){
    return heading(x.name)+section('身份与验证',facts([['所属账号',Product.ctx.me.name],['接入方式',adapter(x.adapter)],['凭据',x.active?'已启用':'已撤销'],['宿主平台',x.verified_platform||'未核验'],['最近平台验证',when(x.verified_at)],['首次成功调用',when(x.first_success_at)],['最近调用',when(x.last_seen)]]))+
      (x.installations?.length?section('安装设备',x.installations.map(i=>row(href('devices'),i.name,i.device_name+' · '+platform(i.platform),i.revoked_at?status('revoked'):'','monitor')+
        (i.revoked_at?'':control('revoke-installation','撤销此安装','','p-text',i.device_id+'/'+i.installation_id))).join('')):'')+
      section('允许的能力',note(x.active?(x.adapter==='native'?'按已批准的范围发起协作、提交回复和查看结果。':'读取已授权的空间、处理来信和受托任务。'):'此凭据的后续调用已停止。'))+(x.active?control('revoke-agent','撤销此接入','','p-btn'):'');
  }
  function view(){
    const {page,id,compact,errors}=Product.ctx, r=current();
    const back=({task:'work',approval:'activity',grant:'grants',agent:'agents',contact:'connections'})[page];
    const top=compact?'':a(href(back),'返回'+({work:'协作',activity:'动态',grants:'授权中心',agents:'我的 Agent',connections:'连接'})[back],'back','p-back');
    if(!r)return top+heading('无法打开这条记录')+(errors.object?Product.banner(errors.object):empty('当前账号无权查看，或记录已失效。'));
    return top+({task,approval,grant,contact,agent})[page](r)+(compact?a(href(page,id),'查看完整详情','upRight','p-full'):'')+
      (!compact&&['task','approval'].includes(page)?a(href(page,id)+'?panel=1','在窄侧栏查看','panel','p-full'):'');
  }
  return {view,current,scopeName,adapter,platform,payload,actionLabel,facts};
})();
