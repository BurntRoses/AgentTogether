'use strict';

// The desktop main process owns the filesystem, device credential and native confirmation.
// The webview can only submit installation IDs present in the current preview.
const ProductSync = (() => {
  const actions={add:'新增配置',update:'更新配置',unchanged:'已配置',remove:'移除配置',manual:'手动接入',conflict:'配置冲突',unavailable:'暂不可用'};
  const states={planned:'待确认',confirmed:'已确认',applied:'已应用',partial:'部分完成',cancelled:'已取消',rolled_back:'已撤销',
    configured:'已配置',adapter_verified:'身份和工具已验证',needs_authorization:'需要身份授权',probe_failed:'验证失败',
    broker_unavailable:'服务暂不可达',vault_unavailable:'凭据库不可用',unchanged:'配置一致',conflict:'配置冲突',not_configured:'未配置',unverified:'未验证'};
  const reasons={select_workspace:'需要先选择该宿主的工作区',manual_connector:'在宿主中手动接入',install_host:'请先安装宿主',
    select_existing_directory:'需要选择现有配置目录',review_existing_service:'核对已有的同名配置',review_configuration:'检查配置文件'};
  const key=()=> 'at-sync-plan:'+Product.ctx.me.id;
  let view, version, busy=false, rootPlan, replacements, previewItem;
  // Older sessions stored just the original plan ID. Each replacement owns one installation.
  function restore(){
    let raw;try{raw=sessionStorage.getItem(key());}catch{return {};}
    if(!raw)return {};
    if(!raw.startsWith('{'))return {root:raw};
    try{return JSON.parse(raw);}catch{return {};}
  }
  function remember(){
    const plans=Object.fromEntries([...replacements].map(([id,plan])=>[id,plan.plan_id]));
    try{sessionStorage.setItem(key(),JSON.stringify({root:rootPlan.plan_id,plans}));}catch{}
  }
  function here(){return version===state.version&&Product.ctx.page==='agents'&&view?.isConnected;}
  async function call(op,request={}){
    const data=await window.agentTogetherSync.invoke(op,request);
    if(!data?.ok){const e=new Error(data?.error?.message||'本机同步暂不可用');e.code=data?.error?.code;throw e;}
    return data;
  }
  const progress=message=>{if(here())view.innerHTML='<div class="p-sync-progress" role="status">'+Product.g('refresh')+h(message)+'</div>';};
  function localPath(value){
    // Home directory names are unnecessary for identifying a user-scoped configuration.
    return (value||'').replace(/^\/Users\/[^/]+\//,'~/').replace(/^\/home\/[^/]+\//,'~/').replace(/^([A-Za-z]:\\Users\\)[^\\]+\\/i,'%USERPROFILE%\\');
  }
  function error(text){if(here()){view.innerHTML='<p class="p-error" role="alert">'+h(text)+'</p>'+Product.control('sync','重新读取','refresh');}}
  const writable=i=>['add','update','remove','unchanged'].includes(i.action);
  const buttonFor=(op,label,id)=>'<button type="button" class="p-text" data-sync="'+op+'" data-id="'+h(id)+'">'+h(label)+'</button>';
  function rowState(plan,item){
    const id=item.installation_id, result=item.result?.status, probe=item.observation?.status;
    const action=(op,label)=>buttonFor(op,label,id);
    if(plan.status==='planned')return [actions[item.action]||item.action,''];
    if(!plan.selected?.includes(id))return [item.action==='conflict'?'配置冲突':'未选择',
      item.action==='conflict'?action('replan','重新预览此项'):''];
    if(plan.status==='rolled_back'||result==='rolled_back')return ['已撤销配置',''];
    if(plan.status==='confirmed')return ['待应用',replacements.has(id)?action('apply','应用此项'):''];
    if(plan.status==='cancelled')return ['已取消',''];
    if(!['configured','unchanged','removed'].includes(result)){
      return [result==='io_error'?'配置写入失败':states[result]||'配置未完成',action('replan','重新预览此项')];
    }
    if(result==='removed')return ['已移除配置',''];
    if(probe==='needs_authorization')return [states[probe],action('authorize','重新授权')];
    if(['probe_failed','broker_unavailable','vault_unavailable','unverified'].includes(probe)||!probe){
      return [states[probe]||'待验证',action('verify','重试验证')];
    }
    if(!['adapter_verified','configured'].includes(probe)){
      return [states[probe]||'配置需复核',action('replan','重新预览此项')];
    }
    return [states[probe],''];
  }
  function items(plan,preview){
    return plan.items.map(original=>{
      const id=original.installation_id;
      const source=preview?plan:replacements.get(id)||plan;
      const i=source.items.find(row=>row.installation_id===id);
      const available=writable(i), chosen=source.selected?.includes(id);
      const fields=(i.diff||[]).map(d=>d.field).filter(Boolean).join('、');
      let [title,action]=rowState(source,i);
      const workbuddy=i.adapter_id==='workbuddy';
      const project=workbuddy&&i.root?i.root.split(/[\\/]/).filter(Boolean).at(-1):'';
      const canChoose=preview && !previewItem && window.agentTogetherSync?.chooseWorkspace &&
        workbuddy && original===plan.items.find(item=>item.adapter_id==='workbuddy');
      if(canChoose){
        if(!i.root)title='待选工作区';
        action+=buttonFor('workspace',project?'添加工作区':'选择工作区',id);
      }
      if(!preview&&replacements.size&&chosen&&i.result?.status==='configured'&&source.status!=='rolled_back'){
        action+=buttonFor('rollback','撤销此项配置',id);
      }
      const prerequisite=i.prerequisites?.map(p=>reasons[p]||p).join(' · ');
      const lines=[
        project?'工作区 '+project:'',
        [ProductDetail.platform(i.platform),i.installation?.version].filter(Boolean).join(' · '),
        preview&&available&&i.config_path?'配置文件 '+i.config_path.split(/[\\/]/).at(-1):'',preview&&fields?'变更字段 '+fields:'',
        preview&&available&&i.action!=='unchanged'?'权限：写入此宿主的协作配置，保存独立安装凭据':'',
        !available && !(canChoose && !i.root)?prerequisite:'',
        !preview&&chosen&&['probe_failed','broker_unavailable','vault_unavailable'].includes(i.observation?.status)?'配置已保存，可单独重试验证。':'',
        (chosen||preview&&!available)?i.result?.message||i.observation?.message:''
      ].filter(Boolean);
      return '<div class="p-sync-row">'+(preview?'<label><input type="checkbox" aria-label="选择 '+h([i.name,project].filter(Boolean).join(' · '))+'" value="'+h(i.installation_id)+'" '+(available?'':'disabled')+'></label>':'<span class="p-symbol">'+Product.g('cpu')+'</span>')+
        '<div><strong>'+h(i.name)+'</strong>'+lines.map(s=>'<small>'+h(s)+'</small>').join('')+(preview&&i.config_path?'<details class="p-sync-path"><summary>配置位置</summary><code>'+h(localPath(i.config_path))+'</code></details>':'')+'</div><div class="p-sync-aside"><span>'+h(title)+'</span>'+action+'</div></div>';
    }).join('');
  }
  const btn=(op,label,primary=false)=>'<button type="button" data-sync="'+op+'" class="p-btn'+(primary?' primary':'')+'">'+h(label)+'</button>';
  function show(plan){
    if(!here())return;
    const preview=plan.status==='planned', confirmed=plan.status==='confirmed';
    const split=!preview&&replacements.size>0;
    let controls;
    if(preview){
      controls=previewItem?btn('back','返回同步结果'):btn('cancel','取消计划');
      if(previewItem&&!plan.items.some(writable))controls+=btn('recheck','重新检查此项',true);
      else controls+=btn('confirm','确认所选配置',true);
    }else if(confirmed)controls=btn('cancel','取消计划')+btn('apply','继续应用',true);
    else if(['rolled_back','cancelled'].includes(plan.status))controls=btn('restart','重新扫描',true);
    else controls=btn('restart','新建计划')+(split?'':btn('rollback','撤销本次配置变更')+btn('verify','重新验证',true));
    const heading=preview?(previewItem?'重新预览此项':'配置预览'):confirmed?'已确认的配置':'同步结果';
    view.innerHTML='<div class="p-sync-step"><strong>'+h(heading)+'</strong>'+(split?'':'<span>'+h(states[plan.status]||plan.status)+'</span>')+'</div>'+
      items(plan,preview)+'<div class="p-sync-controls">'+controls+'</div>';
    const confirm=view.querySelector('[data-sync=confirm]');
    if(confirm){
      confirm.disabled=true;
      view.onchange=()=>confirm.disabled=!view.querySelector('input:checked');
    }
    view.onclick=async event=>{
      const button=event.target.closest('[data-sync]');if(!button||busy)return;
      const op=button.dataset.sync,id=button.dataset.id;
      const source=id?(replacements.get(id)||plan):plan;
      const request={plan_id:source.plan_id};
      if(id)request.installation_ids=[id];
      busy=true;
      try{
        if(op==='workspace'){
          const savedKey=key();
          button.disabled=true;
          const result=await window.agentTogetherSync.chooseWorkspace();
          if(!result?.ok){error(result?.error?.message||'无法选择工作区，请重试。');return;}
          if(result.cancelled){button.disabled=false;if(here())button.focus();return;}
          try{sessionStorage.removeItem(savedKey);}catch{}
          if(here()){
            try{await fresh();}catch(e){error(e.message);}
          }
          return;
        }
        if(op==='restart'){await fresh();return;}
        if(op==='back'){previewItem=null;show(rootPlan);return;}
        if(op==='replan'||op==='recheck'){
          const target=id||previewItem;
          progress('正在重新读取此项配置…');
          const next=await call('plan',{installation_ids:[target],mode:source.mode});
          if(here()){previewItem=target;show(next);}return;
        }
        if(op==='confirm'){
          const selected=[...view.querySelectorAll('input:checked')].map(c=>c.value);
          progress('等待本人确认所选配置…');
          const accepted=await call('confirm',{...request,installation_ids:selected});
          if(!here())return;
          const target=previewItem;
          if(target){replacements.set(target,accepted);request.installation_ids=[target];}
          else rootPlan=accepted;
          remember();previewItem=null;
          progress('正在应用配置并验证所选 Agent…');
          const applied=await call('apply',request);
          if(!here())return;
          if(target)replacements.set(target,applied);else rootPlan=applied;
        }else{
          progress(({cancel:'正在取消计划…',apply:'正在应用配置…',verify:'正在验证身份及工具…',authorize:'等待本人确认重新授权…',rollback:'等待本人确认撤销配置…'})[op]);
          const latest=await call(op,request);
          if(!here())return;
          if(id&&replacements.has(id))replacements.set(id,latest);else rootPlan=latest;
        }
        show(rootPlan);
        if(here())await Product.refresh();
      }catch(e){
        if(here()){
          try{
            if(previewItem)show(plan);
            else {await reloadPlans();show(rootPlan);}
            if(here())view.insertAdjacentHTML('afterbegin','<p class="p-error" role="alert">'+h(e.message)+'</p>');
          }catch{error(e.message);}
        }
      }finally{busy=false;}
    };
  }
  async function reloadPlans(){
    const {root,plans={}}=restore();
    if(!root)return false;
    const original=await call('status',{plan_id:root});
    const entries=await Promise.all(Object.entries(plans).map(async ([id,pid])=>[id,await call('status',{plan_id:pid})]));
    if(here()){rootPlan=original;replacements=new Map(entries);previewItem=null;}
    return true;
  }
  async function fresh(){
    progress('正在扫描本机支持的 Agent…');const found=await call('discover');
    if(!here())return;
    if(!found.items?.length){view.innerHTML=Product.empty('本机未发现支持的宿主')+Product.control('manual','手动接入','plus');return;}
    progress('正在比对配置…');const plan=await call('plan',{installation_ids:found.items.map(i=>i.installation_id)});
    if(here()){rootPlan=plan;replacements=new Map();previewItem=null;remember();show(plan);}
  }
  async function open(){
    if(busy)return;
    version=state.version;
    ProductActions.sheet('同步我的 Agent','<div id="p-sync-content"></div>');view=document.getElementById('p-sync-content');busy=true;
    try{
      progress('正在恢复本次计划…');
      try{if(await reloadPlans()){show(rootPlan);return;}}catch(e){if(e.code!=='unknown_plan')throw e;}
      await fresh();
    }catch(e){error(e.code==='denied'?'请在桌面快捷面板配对这台电脑，并使用相同账号登录。':e.message);}
    finally{busy=false;}
  }
  return {open};
})();
