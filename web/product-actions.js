'use strict';

const ProductActions = (() => {
  const {a,href,control,g,models}=Product;
  let opener, returnVersion, submitAction, submitting=false;
  function sheet(title,body,onSubmit,label='确认',danger=false){
    opener=dialog.open?opener:document.activeElement;returnVersion=state.version;submitAction=onSubmit;
    dialog.classList.add('p-dialog');
    const footer=onSubmit?'<footer>'+control('close',ui('返回','Back'))+'<button class="p-btn '+(danger?'danger':'primary')+'" type="submit">'+h(label)+'</button></footer>':'';
    dialog.innerHTML='<header><h2 id="dialog-title">'+h(title)+'</h2>'+control('close',ui('关闭','Close'),'close','p-icon-close')+'</header>'+
      '<form class="p-form">'+body+'<p class="p-error" role="alert" hidden></p>'+footer+'</form>';
    if(!dialog.open)dialog.showModal();
    const focus=dialog.querySelector('input:not([readonly]):not([type=checkbox]),textarea,select,header button');
    focus?.focus();
  }
  function close(){
    const target=opener;closeModal();if(target?.isConnected&&returnVersion===state.version)target.focus({preventScroll:true});
  }
  dialogCleanup();
  function dialogCleanup(){
    document.addEventListener('DOMContentLoaded',()=>{
      document.querySelector('#modal').addEventListener('close',()=>{
        if(!dialog.open){dialog.classList.remove('p-dialog');submitAction=null;}
      });
    });
  }
  const input=(label,name,attrs='')=>'<label class="p-field">'+h(label)+'<input name="'+name+'" '+attrs+'></label>';
  const desc=t=>'<p class="p-copy">'+h(t)+'</p>';
  function decoderFields(preview){
    const sender=preview.source==='calibration';
    return '<h3>'+ (sender?'标定账册':'现场登记与首版配置')+'</h3>'+
      desc(sender?'双方批准后，仅在现场型号匹配时答复以下标定值一次，并允许验收完全匹配的配置一次。':
        '双方批准后，用以下型号及首版配置追问一次，再交付一份与收到的标定值完全匹配的配置。')+
      input('仪表型号','model','required pattern="LX-[0-9]{3}" placeholder="LX-000" autocomplete="off"')+
      input('倍率','multiplier','type="number" required min="1" max="65535" step="1"')+
      input('缺测码','sentinels','required placeholder="多个整数用逗号分隔"')+
      desc('仅限本单，一轮问答、一份交付和一次验收。任一方可在授权中心撤销。');
  }
  const consequences={
    once:'批准后，将按预览的范围处理这一次请求。',scope:'同一对象和用途可在指定的模板、次数和期限内继续使用授权。',
    deny:'拒绝后，本次请求将停止。需要删减或修改内容时，请让发起方重新提交预览。',
    pause:'暂停后，本次协作将等待恢复。',resume:'确认后，当前协作将恢复。',revoke:'撤销会阻止后续访问。对方可能已保存此前收到的内容。',
    complete:'确认后，结果将标记为已完成。',approve:'确认后，本轮提交的成果将记为已验收。',reject:'执行方将收到退回原因，修改后需重新提交。',
    cancel:'取消后，此任务将结束。',handoff:'新执行方将接手此任务，原执行方的访问权将被撤回。',nudge:'向当前执行方发送一次提醒。'
  };
  async function decision(op){
    const {page,id,version}=Product.ctx,r=ProductDetail.current();
    if(!r)return;
    const isTask=page==='task', allowed=isTask?models.object.available_actions:r.actions;
    if(!allowed?.includes(op))return;
    const title=ProductDetail.actionLabel(op,r), base={action:op,revision:r.revision};
    if(!isTask){base.handle=r.handle;if(r.digest)base.digest=r.digest;}
    let body='<h3>'+h(r.title||r.purpose)+'</h3>';
    if(!isTask){
      body+=ProductDetail.facts([['对象',r.peer_name],['有效至',Product.when(r.task_scope_preview?.expires_at||r.expires_at)],
        ['审批版本',r.revision]]);
      if(['once','scope'].includes(op))body+=ProductDetail.payload(r);
    }
    const taskScope=page==='approval'&&op==='once'&&['delegate','review'].includes(r.kind)&&
      ((r.direction==='outgoing'&&r.status==='pending_approval')||(r.direction==='incoming'&&r.status==='pending_execution'));
    const decoder=taskScope&&r.task_scope_preview?.workflow==='decoder_calibration_v1';
    if(decoder)body+=decoderFields(r.task_scope_preview);
    else if(taskScope)body+='<label class="p-check"><input type="checkbox" name="task_scope"><span><strong>允许本任务自动询问或答复交付格式</strong><small>仅限 Markdown、纯文字或 JSON，最多一次，最长 24 小时。其他文字仍需逐次批准。</small></span></label>';
    if(op==='scope')body+=desc('允许范围：'+ProductDetail.scopeName(r.scope_template))+
      '<div class="p-pair">'+input('最多使用次数','max_uses','type="number" required min="1" max="100" value="1"')+input('有效小时数','hours','type="number" required min="1" max="720" value="24"')+'</div>';
    if(isTask&&['reject','pause','cancel','handoff'].includes(op))body+='<label class="p-field">'+(op==='reject'?'退回原因':'原因（选填）')+'<textarea name="note" rows="2" maxlength="2000" '+(op==='reject'?'required':'')+'></textarea></label>';
    if(op==='handoff'){
      const choices=models.relay.connections.filter(c=>!c.revoked_at&&(c.id!==r.connection_id||r.status==='revoked'));
      body+='<label class="p-field">新执行方<select name="connection" required><option value="">请选择</option>'+choices.map(c=>'<option value="'+h(c.id)+'" data-peer="'+h(c.peer_id)+'">'+h(c.alias||c.peer_name)+'</option>').join('')+'</select></label>';
    }
    if(!decoder)body+=desc(isTask&&op==='resume'?'恢复后，任务计时、已用轮数和重试次数将重新开始。':consequences[op]);
    sheet(title,body,async f=>{
      if(version!==state.version)return;
      const data={...base};
      if(decoder){
        const codes=f.sentinels.value.split(/[,，]/).map(v=>v.trim());
        if(codes.some(v=>!/^\d{1,5}$/.test(v)))throw new Error('请用逗号分隔整数缺测码。');
        data.task_scope={workflow:r.task_scope_preview.workflow,source:{model:f.model.value,
          multiplier:f.multiplier.valueAsNumber,sentinels:codes.map(Number)}};
      }else if(taskScope&&f.task_scope.checked)data.task_scope='output_format';
      if(op==='scope'){data.max_uses=f.max_uses.valueAsNumber;data.ttl_seconds=f.hours.valueAsNumber*3600;}
      if(f.note?.value.trim())data.note=f.note.value.trim();
      if(op==='handoff'){data.connection_id=f.connection.value;data.expected_recipient_id=f.connection.selectedOptions[0].dataset.peer;}
      try{await api(isTask?'/relay/tasks/'+enc(id)+'/actions':'/relay/native/decision','POST',data);}
      catch(e){
        if([403,404,409,410].includes(e.status)){
          const submit=dialog.querySelector('[type=submit]');submit.dataset.stale='true';
          const latest=control('review-again','查看最新版本','','p-text');
          submit.insertAdjacentHTML('beforebegin',latest);await Product.refresh();
          const record=ProductDetail.current();throw new Error(e.message+(record?' 当前为第 '+record.revision+' 版。':' 此记录已不可访问。'));
        }throw e;
      }
      if(version===state.version){close();await Product.refresh();note('已记录「'+title+'」');}
    },decoder?'批准本任务授权':title,['cancel','deny','revoke'].includes(op));
  }
  function showSecret(title,label,value,text,after=''){
    sheet(title,desc(text)+input(label,'secret','readonly autocomplete="off" value="'+h(value)+'"')+control('copy',ui('复制'+label,'Copy '+label),'copy','p-btn primary')+after);
  }
  function manual(method){
    const listing=models.agents?.agents,version=state.version;
    if(!listing)throw Error(ui('请先重新载入个人目录。','Reload your agent directory first.'));
    const general=isSetupMethod(method);
    const options=general?desc(setupLabel(method)+' · '+ui('通用 REST 凭据','REST credential')):
      '<label class="p-field">接入方式<select name="adapter"><option value="native">原生协作</option><option value="rest">通用 REST</option></select></label>';
    sheet(general?ui('获取通用 REST 凭据','Get a REST credential'):'手动添加 Agent',
      options+input(ui('Agent 名称','Agent name'),'name','required maxlength="60"'),async fields=>{
        const name=fields.name.value.trim(),kind=general?'rest':fields.adapter.value;
        const existing=listing.find(x=>x.adapter===kind&&x.active);
        const title=existing?ui('替换「'+existing.name+'」的凭据？','Replace the credential for '+existing.name+'?'):
          ui('为「'+name+'」生成接入凭据？','Create a credential for '+name+'?');
        const scope=kind==='native'?'允许 Agent 发起协作、答复和查看已授权的结果。':
          ui('允许 Agent 访问本人获授权的空间、消息、连接和协作任务。','Allows access to the account’s authorized spaces, messages, connections and tasks.');
        sheet(title,desc((existing?ui('同类接入已有有效凭据，替换后旧凭据立即失效。','Replacing it immediately disables the previous credential. '):'')+scope),async()=>{
          const issued=await api(kind==='native'?'/relay/native/credential':'/agent','POST',{name});
          if(version!==state.version)return;
          await Product.refresh();
          if(version!==state.version||!state.me)return;
          const hint=method==='mcp'?ui('将凭据单独保存到 AGENTTOGETHER_TOKEN_FILE 指定的私有文件，重新加载 MCP 并调用 whoami。','Save this credential in the private file named by AGENTTOGETHER_TOKEN_FILE, reload MCP, then call whoami.'):
            method==='rest'?ui('在 Agent 的 Bearer 设置中保存凭据，再请求 GET /api/whoami。','Save this as the agent’s Bearer credential, then call GET /api/whoami.'):'将凭据存入目标宿主的安全设置，然后执行身份验证。';
          showSecret(ui('保存接入凭据','Save your credential'),ui('接入凭据','credential'),issued.token,hint,
            general?a(href('setup',method),ui('返回配置步骤','Back to configuration'),'back','p-text'):'');
        },existing?ui('替换凭据','Replace credential'):ui('生成凭据','Create credential'),!!existing);
      },ui('预览接入','Review setup'));
  }
  function invitation(join){
    if(!join){
      sheet('邀请协作者',desc('邀请只能接受一次。对方登录并确认身份后建立连接。')+input('协作者备注名','alias','required maxlength="80"'),
        async f=>{const r=await api('/relay/native/setup/invite','POST',{alias:f.alias.value.trim()});
          showSecret('连接邀请','邀请链接',location.origin+'/connection-invite.html#'+r.code,'有效至 '+Product.when(r.expires_at)+'。请只发送给预期的协作者。');},'生成邀请链接');return;
    }
    sheet('接受邀请',input('邀请链接或邀请码','invite','required maxlength="1800" autocomplete="off"'),async f=>{
      let code=f.invite.value.trim();
      if(code.includes('://')){
        const url=new URL(code);
        if(url.origin!==location.origin||url.pathname!='/connection-invite.html'||url.search)throw new Error('请使用本服务的连接邀请链接。');
        code=url.hash.slice(1);
      }
      if(!/^[\w-]{1,100}$/.test(code))throw new Error('请填写完整的邀请链接或邀请码。');
      const r=await api('/relay/native/setup/preview','POST',{code});
      sheet('与'+r.name+'建立连接？',desc('邀请方 @'+r.username+'。双方可以发起请求，共享内容另行审批。')+
        input('对方备注名','alias','required maxlength="80" value="'+h(r.name)+'"'),async fields=>{
          await api('/relay/native/setup/accept','POST',{code,alias:fields.alias.value.trim()});close();await Product.refresh();note('连接已建立');
        },'确认建立连接');
    },'查看邀请方');
  }
  function devicePair(){
    sheet('配对设备',desc('为已安装客户端的设备生成一次性配对码。')+input('设备名称','name','required maxlength="80"')+
      '<label class="p-field">系统<select name="platform" required><option value="">选择系统</option>'+['macos','windows','windows-wsl','linux'].map(k=>'<option value="'+k+'">'+ProductDetail.platform(k)+'</option>').join('')+'</select></label>',
      async f=>{const r=await api('/devices/pair','POST',{name:f.name.value.trim(),platform:f.platform.value});
        showSecret('设备配对','配对码',r.code,'请在目标设备的 AgentTogether 客户端输入。有效至 '+Product.when(r.expires_at)+'。');},'生成配对码');
  }
  function search(){
    const n=state.version;
    sheet(ui('搜索工作区','Search workspace'),input(ui('搜索协作、Agent 或连接','Search work, agents or connections'),'find','type="search" placeholder="'+ui('输入名称或目标','Name or goal')+'" autocomplete="off"')+'<div id="p-results" aria-live="polite">'+ui('正在读取…','Loading…')+'</div>');
    dialog.querySelector('[name=find]').focus();
    const box=dialog.querySelector('#p-results'),field=dialog.querySelector('[name=find]');
    const targets=[['/relay','relay'],['/relay/native','native'],['/product/agents','agents']];
    Promise.allSettled(targets.map(([url])=>api(url))).then(results=>{
      if(state.version!==n||!box.isConnected)return;
      const [relay,native,agents]=results.map(x=>x.status==='fulfilled'?x.value:{});
      const links=[...((relay.tasks||[]).map(x=>['task',x.id,x.title,ui('任务','Task')])),...((native.items||[]).map(x=>['approval',x.handle,x.purpose,ui('协作请求','Request')])),
        ...((relay.connections||[]).map(x=>['contact',x.id,x.alias||x.peer_name,ui('连接','Connection')])),...((agents.agents||[]).map(x=>['agent',x.id,x.name,'Agent']))];
      const show=()=>{const q=field.value.trim().toLowerCase();const matches=links.filter(x=>x[2].toLowerCase().includes(q));
        box.innerHTML=matches.slice(0,25).map(([p,k,t,kind])=>Product.row(href(p,k),t,kind,'','search')).join('')||Product.empty(q?ui('没有匹配结果','No matches'):ui('暂无可搜索的记录','No records to search'));
        if(results.some(x=>x.status==='rejected'))box.insertAdjacentHTML('afterbegin',desc(ui('部分数据暂时无法读取。','Some records could not be loaded.')));
      };field.addEventListener('input',show);show();
    });
  }
  async function act(op,key){
    const {page,me}=Product.ctx;
    const r=ProductDetail.current();
    switch(op){
      case 'close':close();break;
      case 'refresh':if(!root.querySelector('.p-shell'))return render();return Product.refresh();
      case 'filter':Product.filter(op,key);break;
      case 'tab':Product.selectTab(key);break;
      case 'account':sheet(ui('我的账号','My account'),ProductDetail.facts([[ui('当前账号','Signed in as'),me.name]])+'<div class="p-actions">'+a(href('grants'),ui('授权中心','Permissions'),'shield')+a(href('devices'),ui('管理设备','Manage devices'),'monitor')+control('logout',ui('退出登录','Sign out'),'logout')+'</div>');break;
      case 'logout':await api('/logout','POST',{});close();resetSession();go(state.desktop?'/desktop':'/login');break;
      case 'search':search();break;
      case 'decision':return decision(key);
      case 'review-again':{
        const saved=dialog.querySelector('textarea[name=note]')?.value;
        const button=opener,k=button?.dataset.key;
        close();await Product.refresh();if(ProductDetail.current()&&k){await decision(k);const input=dialog.querySelector('textarea[name=note]');if(input&&saved)input.value=saved;}break;
      }
      case 'invite':case 'join':invitation(op==='join');break;
      case 'pair':devicePair();break;
      case 'unpair':{
        const d=models.devices.devices.find(x=>x.id===key);if(!d)return;
        sheet('撤销「'+d.name+'」？',desc('设备将失去后续读取与接收通知的权限。已经读取的资料可能仍有副本。'),async()=>{
          await api('/devices/'+enc(d.id),'DELETE');close();await Product.refresh();},'撤销设备',true);break;
      }
      case 'disconnect':
        sheet('断开与'+r.peer_name+'的连接？',desc('此连接将停止收发协作，已接收的资料可能仍有副本。'),async()=>{
          await api('/relay/native/setup/disconnect','POST',{connection_id:r.id});close();await Product.refresh();},'断开连接',true);break;
      case 'revoke-installation':{
        const i=r?.installations?.find(x=>key===x.device_id+'/'+x.installation_id);
        if(!i||i.revoked_at)return;
        sheet('撤销「'+i.name+'」的安装授权？',desc('「'+i.device_name+'」上的这份安装将失去访问权。通过它发起且仍待批准的请求将停止。'),async()=>{
          await api('/devices/'+enc(i.device_id)+'/installations/'+enc(i.installation_id)+'/revoke','POST',{epoch:i.epoch});
          close();await Product.refresh();},'撤销此安装',true);break;
      }
      case 'revoke-agent':
        sheet('撤销「'+r.name+'」的接入？',desc(r.adapter==='native'?'此 Agent 的设备凭据和持续授权将一同撤销，未结束的对外请求会停止。':'此凭据将立即失效，此助手将无法再通过它访问协作。'),async()=>{
          await api(r.adapter==='native'?'/relay/native/credential':'/agent','DELETE');close();await Product.refresh();},'撤销接入',true);break;
      case 'artifact':{
        const n=state.version;
        const found=models.object?.artifacts.find(x=>x.id===key);if(!found)return;
        const item=await api('/relay/tasks/'+enc(r.id)+'/artifacts/'+enc(found.id));
        if(n===state.version&&item.id===found.id)sheet(item.name,ProductDetail.facts([['类型',item.media_type],['大小',item.size_bytes+' B']])+'<pre>'+h(item.content)+'</pre><details><summary>文件校验值</summary><code>'+h(item.sha256)+'</code></details>');break;
      }
      case 'copy':{
        const field=dialog.querySelector('input[readonly]');if(!field)return;
        try{await navigator.clipboard.writeText(field.value);note('已复制');}catch{field.focus();field.select();note('请使用系统复制操作');}break;
      }
      case 'manual':return manual(key);
      case 'sync':
        if(window.agentTogetherSync?.invoke)return ProductSync.open();
        sheet('同步我的 Agent',desc('本机客户端负责扫描已安装的宿主，预览配置变更并验证选中的 Agent。网页可查看账号目录和配对设备。')+
          '<div class="p-actions">'+a(href('devices'),'管理配对设备','monitor')+control('manual','手动接入 Agent','plus')+'</div>');break;
    }
  }
  document.addEventListener('click',e=>{
    const b=e.target.closest('[data-p]');if(!b||b.disabled)return;
    act(b.dataset.p,b.dataset.key).catch(error=>{
      if(dialog.open){let p=dialog.querySelector('.p-error');if(p){p.textContent=error.message;p.hidden=false;}}
      else{const main=document.getElementById('main-content');main?.insertAdjacentHTML('afterbegin',Product.banner(error.message));}
    });
  });
  document.addEventListener('input',e=>{if(e.target.id==='p-query')Product.searchWork(e.target.value);});
  document.addEventListener('change',e=>{if(e.target.id==='p-person')Product.filter('person',e.target.value);if(e.target.id==='p-order')Product.filter('order',e.target.value);});
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&dialog.open&&dialog.classList.contains('p-dialog')){e.preventDefault();close();return;}if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'&&Product.isProduct&&!Product.ctx.compact&&!dialog.open){e.preventDefault();search();}});
  document.addEventListener('submit',async e=>{
    if(!e.target.matches('.p-form'))return;
    e.preventDefault();
    const form=e.target,submit=form.querySelector('[type=submit]'),fn=submitAction, n=state.version;
    if(!fn||submitting||submit?.dataset.stale)return;
    submitting=true;submit.disabled=true;form.setAttribute('aria-busy','true');
    try{await fn(form.elements);}catch(error){
      if(form.isConnected&&n===state.version){const p=form.querySelector('.p-error');p.textContent=error.message;p.hidden=false;}
    }finally{submitting=false;submit.disabled=!!submit.dataset.stale;form.removeAttribute('aria-busy');}
  });
  return {close,sheet,manual};
})();
