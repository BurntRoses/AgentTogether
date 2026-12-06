'use strict';

// Every screen below is a projection of the signed-in owner's broker responses.
const Product = (() => {
  const nav = [
    ['activity','动态','inbox'], ['work','协作','layers'], ['agents','我的 Agent','cpu'], ['connections','连接','users']
  ];
  const titles = { ...Object.fromEntries(nav.map(([key,label])=>[key,label])), devices:'设备', grants:'授权中心', panel:'协作侧栏', attention:'协作提醒',
    task:'任务详情', approval:'协作请求', grant:'授权详情', contact:'连接详情', agent:'Agent 详情' };
  const glyphs = {
    inbox:'M3 13 6 5h12l3 8v6H3zM3 13h5l2 3h4l2-3h5', layers:'m3 7 9-5 9 5-9 5zM3 12l9 5 9-5M3 17l9 5 9-5',
    cpu:'M6 6h12v12H6zM9 3v3m6-3v3M9 18v3m6-3v3M3 9h3m-3 6h3m12-6h3m-3 6h3',
    shield:'m12 3 8 3v6c0 5-4 8-8 10-4-2-8-5-8-10V6zM8.5 12l2.5 2.5 4.5-5',
    monitor:'M3 4h18v13H3zM12 17v4m-5 0h10',
    list:'M8 6h13M8 12h13M8 18h13M3 6h.1M3 12h.1M3 18h.1', folder:'M3 6h6l2 2h10v12H3z',
    alert:'m12 3 10 18H2zM12 9v5m0 3v.1', file:'M5 3h9l5 5v13H5zM14 3v6h5M8 13h8m-8 4h6',
    panel:'M3 4h18v16H3zM15 4v16', chevron:'m9 5 7 7-7 7', logout:'M12 4H4v16h8m-1-8h10m-4-4 4 4-4 4'
  };
  const uuid=/^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i;
  const models={};
  let page, id, compact, version, timer, sequence=0, time, errors={}, flags={}, me, tab, selectedFilter='all', participant='', order='new', query='', ownerId;
  const handles=p=>p==='home'||p==='desktop'||Object.hasOwn(titles,p);
  const safeRoute=p=>/^\/agents\?(?:setup=(?:mcp|rest)|client=[a-zA-Z0-9][a-zA-Z0-9_-]{0,63})$/.test(p)||/^\/(?:activity|work|agents|connections|devices|grants|panel|attention|task|approval|contact|agent|grant)(?:\/[\w-]+)?(?:\?(?:panel=1(?:&tab=(?:overview|history|files|access))?|tab=(?:overview|history|files|access)(?:&panel=1)?))?$/.test(p);
  function clear(){ Object.keys(models).forEach(k=>delete models[k]);ownerId=null;me=null;query='';participant='';selectedFilter='all';order='new'; }
  function leave(){ clearTimeout(timer);sequence++; }
  function g(name){return Object.hasOwn(glyphs,name)?'<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="'+glyphs[name]+'"/></svg>':icon(name);}
  const href=(p,k='')=>'#/'+p+(k?'/'+enc(k):'');
  const a=(url,label,glyph='',cls='p-btn')=>'<a class="'+cls+'" href="'+h(url)+'">'+(glyph?g(glyph):'')+h(label)+'</a>';
  const control=(op,label,glyph='',cls='p-btn',key='')=>'<button type="button" class="'+cls+'" data-p="'+h(op)+'" data-key="'+h(key)+'">'+(glyph?g(glyph):'')+h(label)+'</button>';
  const panelParam=()=>compact?'?panel=1':'';
  const recordLink=(r)=>href(r.type,r.id)+panelParam();
  const activeArea=()=>({task:'work',approval:'work',contact:'connections',agent:'agents',grant:'grants',devices:'agents'})[page]||page;
  const peer=k=>k===me?.id?ui('我','Me'):models.relay?.connections.find(c=>c.peer_id===k)?.alias||ui('协作者','Collaborator');
  const when=x=>x?dt(x):ui('尚无记录','No record yet');
  const englishStates={requested:'Awaiting acceptance',accepted:'In progress',submitted:'In review',completed:'Completed',
    rejected:'Declined',revoked:'Revoked',paused:'Paused',cancelled:'Canceled',canceled:'Canceled',blocked:'Blocked',failed:'Failed',
    pending_approval:'Awaiting approval to send',pending_execution:'Awaiting approval to proceed',dispatched:'Delivered',
    result_available:'Result ready',result_unavailable:'Result restricted',denied:'Declined',expired:'Expired',
    active:'Active',exhausted:'Limit reached',archived:'Archived',connected:'Connected'};
  const label=(s,type)=>ui((type==='task'?Relay.states[s]:Relay.nativeStatuses[s])||Relay.states[s]||({archived:'已归档',connected:'已连接'})[s]||s||'状态未知',englishStates[s]||s||'Unknown status');
  const reasons={'等待执行方接单':'Waiting for acceptance','等待执行方提交成果':'Waiting for delivery','等待委托方验收':'Waiting for review',
    '等待委托方恢复':'Waiting to resume','成果已验收':'Delivery accepted','等待发送方本人批准这份内容':'Waiting for the sender’s approval',
    '等待接收方本人批准执行':'Waiting for the recipient’s approval','已送达，等待对方答复':'Waiting for a reply','已收到回复，等待发起方确认':'Waiting for confirmation',
    '发起方已确认结果':'Result confirmed','本人已拒绝':'Request declined','授权已撤销':'Access revoked','授权已暂停':'Access paused',
    '授权已过期':'Access expired','发起方已取消':'Canceled by the sender','回复授权已失效':'Reply access expired',
    '等待关联追问获批或得到答复':'Waiting for a follow-up','回复等待本人批准':'Reply awaiting approval','回复已送达发起方':'Reply delivered','等待你的助手答复':'Waiting for your agent'};
  function status(s,type){
    const tone=['pending_approval','pending_execution','submitted','result_available','blocked','rejected','paused'].includes(s)?'attention':
      ['completed','active','accepted','dispatched','connected'].includes(s)?'positive':'neutral';
    return '<span class="p-status '+tone+'"><i></i>'+h(label(s,type))+'</span>';
  }
  function rows(){
    const tasks=(models.relay?.tasks||[]).map(t=>({type:'task',id:t.id,title:t.title,status:t.status,person:peer(t.owner_id===me.id?t.recipient_id:t.owner_id),personId:t.owner_id===me.id?t.recipient_id:t.owner_id,
      reason:t.pending_issue||({requested:'等待执行方接单',accepted:'等待执行方提交成果',submitted:'等待委托方验收',paused:'等待委托方恢复',completed:'成果已验收'})[t.status]||label(t.status),
      attention:t.owner_id===me.id&&(['submitted','rejected','blocked'].includes(t.status)||!!t.pending_issue),at:t.updated_at}));
    const items=(models.native?.items||[]).map(r=>({type:'approval',id:r.handle,title:r.purpose,status:r.status,person:r.peer_name,personId:r.peer_id,reason:r.waiting_reason,
      attention:r.actions.includes('once')||r.actions.includes('complete'),todo:r.actions.includes('once')?(r.direction==='outgoing'?ui('待你批准发送给 ','Approve sending to ')+r.peer_name:ui('待你批准执行 · 来自 ','Approve request from ')+r.peer_name):r.actions.includes('complete')?ui('待你确认结果 · ','Review result from ')+r.peer_name:null,at:r.delivered_at||r.created_at}));
    return [...tasks,...items].sort((a,b)=>(Date.parse(b.at)||0)-(Date.parse(a.at)||0));
  }
  const ended=r=>['completed','revoked','denied','expired','cancelled','canceled','exhausted','archived'].includes(r.status);
  function row(url,title,line,tail='',glyph='layers',tone=''){
    return '<a class="p-row" href="'+h(url)+'"><span class="p-symbol '+tone+'">'+g(glyph)+'</span><span class="p-row-copy"><strong>'+h(title)+'</strong><small>'+h(line)+'</small></span><span class="p-row-tail">'+tail+'</span>'+g('chevron')+'</a>';
  }
  function recordRow(r,mode=''){
    const tail=mode==='todo'?'<span class="p-review">'+(r.type==='approval'?ui('查看请求','Review request'):ui('查看任务','Review task'))+'</span><time datetime="'+h(r.at)+'">'+h(when(r.at))+'</time>':status(r.status,r.type);
    return row(recordLink(r),r.title,mode==='todo'&&r.todo?r.todo:[r.person,ui(r.reason,reasons[r.reason]||r.reason)].filter(Boolean).join(' · '),tail,mode==='todo'?'shield':r.type==='task'?'plan':'chat',mode==='todo'?'warm':'');
  }
  const empty=(title,link='')=>'<div class="p-empty">'+g('inbox')+'<div>'+h(title)+(link?'<div>'+link+'</div>':'')+'</div></div>';
  const section=(title,content,aux='')=>'<section class="p-section"><header><h2>'+h(title)+'</h2>'+aux+'</header>'+content+'</section>';
  const heading=(title,actions='')=>'<header class="p-heading"><h1 tabindex="-1">'+h(title)+'</h1><div class="p-actions">'+actions+'</div></header>';
  const timestamp=()=>time?'<span class="p-clock">'+g('clock')+ui('更新于 ','Updated ')+h(time.toLocaleTimeString(uiLanguage,{hour:'2-digit',minute:'2-digit'}))+'</span>':'';
  function home(){
    const all=rows(),complete=!errors.relay&&!errors.native;
    const more=a(href('work'),ui('全部协作','All work'),'chevron','p-text p-all-work');
    const date=new Date().toLocaleDateString(uiLanguage,{month:'long',day:'numeric',weekday:'long'});
    const head='<div class="p-activity-date">'+h(date)+'</div>'+heading(ui('动态','Activity'),timestamp());
    if(!all.length){
      if(!complete)return head;
      const connected=models.relay.connections.some(c=>!c.revoked_at);
      const intro=connected?ui('还没有协作动态','No activity yet'):ui('开始你的第一次协作','Start your first collaboration');
      const copy=connected?ui('在你的 Agent 里发起协作，请求和结果会出现在这里。','Ask your agent to work with a collaborator. Requests and results will appear here.'):
        ui('先接入自己的 Agent，再邀请协作者。双方的请求和结果都会出现在这里。','Connect your agent and invite a collaborator. Your requests and results will appear here.');
      return head+'<section class="p-first-work"><img src="/assets/brand.svg" width="54" height="54" alt=""><h2>'+intro+'</h2><p>'+copy+'</p><div class="p-actions">'+
        (connected?a(href('connections'),ui('查看协作者','View collaborators'),'users','p-btn primary'):a(href('setup'),ui('接入我的 Agent','Connect my agent'),'cpu','p-btn primary')+
        a(href('connections'),ui('管理邀请','Manage invitations'),'','p-text'))+'</div></section>';
    }
    const groups={todo:[],working:[],done:[],closed:[]};
    for(const r of all){
      const key=r.attention?'todo':['completed','result_available'].includes(r.status)?'done':ended(r)?'closed':'working';
      groups[key].push(r);
    }
    const group=(key,title)=>{
      const items=groups[key];if(!items.length)return '';
      const visible=key==='todo'?items:items.slice(0,6);
      return section(title,visible.map(r=>recordRow(r,key)).join(''),'<span class="p-count">'+items.length+'</span>');
    };
    const quiet=!groups.todo.length&&complete?'<p class="p-caught-up">'+g('check')+ui('暂时没有需要你处理的事项','You’re all caught up')+'</p>':'';
    return head+quiet+group('todo',ui('需要你处理','Needs your attention'))+group('working',ui('正在协作','In progress'))+
      group('done',ui('近期结果','Recent results'))+group('closed',ui('已结束','Closed'))+more;
  }
  function workList(){
    let all=rows();
    const people=new Map(all.map(r=>[r.personId,r.person]));
    const filters=[['all','全部'],['current','进行中'],['todo','待处理'],['done','已完成'],['closed','已结束']];
    const toolbar='<div class="p-filters"><div class="p-segments" aria-label="协作状态">'+filters.map(([v,t])=>'<button data-p="filter" data-key="'+v+'" aria-pressed="'+(selectedFilter===v)+'">'+t+'</button>').join('')+'</div></div>';
    const opts=(v,t,current)=>'<option value="'+h(v)+'"'+(current===v?' selected':'')+'>'+h(t)+'</option>';
    const selectors='<div class="p-tools"><label class="p-search">'+g('search')+'<input id="p-query" aria-label="搜索协作" placeholder="搜索协作" value="'+h(query)+'"></label><select id="p-person" aria-label="按参与者筛选">'+opts('','全部参与者',participant)+[...people].map(([v,t])=>opts(v,t,participant)).join('')+'</select><select id="p-order" aria-label="排序">'+opts('new','最近变化',order)+opts('old','最早变化',order)+opts('name','目标名称',order)+'</select></div>';
    all=all.filter(r=>(!participant||participant===r.personId)&&[r.title,r.person,r.reason].join(' ').toLowerCase().includes(query.toLowerCase())&&
      (selectedFilter==='all'||selectedFilter==='current'&&!ended(r)||selectedFilter==='todo'&&r.attention||selectedFilter==='done'&&r.status==='completed'||selectedFilter==='closed'&&ended(r)&&r.status!=='completed'));
    if(order==='old')all.reverse();else if(order==='name')all.sort((a,b)=>a.title.localeCompare(b.title,'zh-CN'));
    return heading('协作')+toolbar+selectors+'<div id="p-matches">'+(all.length?all.map(r=>recordRow(r)).join(''):empty('没有符合条件的协作'))+'</div>';
  }
  function grants(){
    const requests=(models.native?.items||[]).filter(i=>i.actions.includes('once'));
    const permits=models.native?.grants||[];
    const grantRow=r=>row(href('grant',r.handle),r.purpose,r.peer_name+' · '+ProductDetail.scopeName(r.template),status(r.status),'key');
    return heading('授权中心')+section('待审批',requests.length?requests.map(i=>recordRow(rows().find(r=>r.id===i.handle),'todo')).join(''):empty(errors.native?'审批记录暂不可用':'暂无待审批请求'))+
      [['已授予',permits.filter(g=>['active','paused'].includes(g.status))],['已撤销或失效',permits.filter(g=>!['active','paused'].includes(g.status))]].map(([t,rs])=>section(t,rs.length?rs.map(grantRow).join(''):empty(errors.native?'授权记录暂不可用':'暂无记录'))).join('');
  }
  function agents(){
    const list=models.agents?.agents||[];
    const client=routeInfo().search.get('client');
    const target=validClient(client)?clientName(client):'';
    const method=routeInfo().search.get('setup');
    const headingText=isSetupMethod(method)?setupLabel(method):target?'接入 '+target:ui('我的 Agent','My agents');
    const primary=isSetupMethod(method)?control('manual',ui('获取通用 REST 凭据','Get a REST credential'),'key','p-btn primary',method):control('sync','同步我的 Agent','refresh','p-btn primary');
    return heading(headingText,primary)+
      (target?'<p class="p-copy">在配置预览中勾选要接入的 '+h(target)+'，核对变更后确认。也可以从个人目录手动添加。</p>':'')+
      section('个人目录',list.length?list.map(x=>row(href('agent',x.id),x.name,ProductDetail.adapter(x.adapter)+' · '+(x.verified_platform||'宿主未核验'),'<span class="p-meta">'+(x.active?(x.last_seen?'有调用记录':'等待首次调用'):'已撤销')+'</span>','cpu')).join(''):empty(errors.agents?'目录暂不可用':'还没有已登记的 Agent'),control('manual','手动添加','plus','p-text'))+
      section('设备',row(href('devices'),'管理设备','查看已配对设备，或连接新设备','','monitor'));
  }
  function contacts(){
    const list=models.relay?.connections||[];
    return heading('连接',control('join','接受邀请')+control('invite','邀请协作者','plus','p-btn primary'))+
      section('协作者',list.length?list.map(c=>row(href('contact',c.id),c.alias||c.peer_name,[c.peer_name,c.peer_agent].filter(Boolean).join(' · '),status(c.revoked_at?'revoked':'connected'),'users')).join(''):empty(errors.relay?'暂时无法读取连接':'还没有协作者，可通过邀请建立连接'));
  }
  function devices(){
    const list=models.devices?.devices||[];
    return heading('设备',control('pair','配对设备','plus','p-btn primary'))+section('我的设备',list.length?list.map(d=>'<div class="p-device"><span class="p-symbol">'+g('monitor')+'</span><div><strong>'+h(d.name)+'</strong><small>'+h(ProductDetail.platform(d.platform))+' · 最近连接 '+h(when(d.last_seen))+'</small></div>'+(d.revoked_at?status('revoked'):control('unpair','撤销设备','','p-text',d.id))+'</div>').join(''):empty(errors.devices?'设备列表暂不可用':'还没有已配对的设备'));
  }
  function banner(s){return '<div class="p-banner" role="alert">'+g('alert')+'<span>'+h(s)+'</span>'+control('refresh',ui('重试','Retry'),'','p-text')+'</div>';}
  const logo=()=>'<a class="p-brand" href="#/activity"><img src="/assets/brand.svg" width="30" height="30" alt=""><b>AgentTogether</b></a>';
  function attention(){
    const feed=models.attention;
    if(!feed || feed.owner_id!==me.id)return heading('协作提醒');
    const labels={send:'待你批准发送',execute:'待你批准执行',review:'待你验收',issue:'需要你介入',result:'已完成'};
    const renderItem=item=>row(href(item.type,item.id)+'?panel=1',item.title,labels[item.category], '',
      item.category==='issue'?'alert':item.category==='result'?'file':'shield');
    const pending=feed.pending.length?feed.pending.map(renderItem).join(''):empty('当前无需你处理');
    return heading('协作提醒',control('refresh','刷新','','p-text'))+section('需要你处理',pending)+
      (feed.results.length?section('最近结果',feed.results.map(renderItem).join('')):'');
  }
  function shell(body){
    const area=activeArea(), count=rows().filter(r=>r.attention).length;
    const englishNav={activity:'Activity',work:'Collaborations',agents:'My agents',connections:'Connections'};
    const navLink=([k,t,i])=>'<a href="'+href(k)+'"'+(area===k?' aria-current="page"':'')+'>'+g(i)+'<span>'+ui(t,englishNav[k])+'</span>'+(k==='activity'&&count?'<b>'+count+'</b>':'')+'</a>';
    const side='<aside class="p-side">'+logo()+'<nav aria-label="'+ui('主导航','Main navigation')+'">'+nav.map(navLink).join('')+'</nav><div class="p-side-foot">'+a(href('grants'),ui('授权中心','Permissions'),'shield',area==='grants'?'p-secondary selected':'p-secondary')+a(href('devices'),ui('设备','Devices'),'monitor','p-secondary')+'</div></aside>';
    const parent=ui(titles[area]||'动态',englishNav[area]||titles[area]);
    const panelNav=page==='attention'?a(href('agents'),'管理连接','', 'p-text'):
      a(href('attention'),'协作提醒','', 'p-text');
    const full='<header class="p-top"><div class="p-crumb">'+g('layers')+'<span>'+ui('工作区','Workspace')+'</span><i>/</i>'+h(parent)+'</div><div class="p-top-tools">'+(page==='activity'?languageButton():'')+control('search',ui('搜索','Search'),'search','p-search-launch')+control('account',me?.name||ui('账号','Account'),'user','p-account')+'</div></header>';
    return '<div class="p-shell'+(compact?' compact':'')+'">'+(compact?'':side)+'<div class="p-stage">'+(compact?'<header class="p-panel-head">'+g('panel')+'<strong>协作侧栏</strong>'+panelNav+'</header>':full)+'<main id="main-content" class="p-main'+(page==='activity'?' p-activity':'')+'">'+body+'</main></div></div>';
  }
  function draw(){
    let body;
    if(flags.loading){body=heading(page==='activity'?ui('动态','Activity'):titles[page])+'<p class="p-muted" role="status">'+ui('正在读取…','Loading…')+'</p>';}
    else if(page==='attention')body=attention();
    else if(page==='panel')body=heading('当前协作')+empty('尚未选择协作',a(href('work'),'选择协作','', 'p-text'));
    else if(page==='activity')body=home();
    else if(page==='work')body=workList();
    else if(page==='agents')body=agents();
    else if(page==='connections')body=contacts();
    else if(page==='grants')body=grants();
    else if(page==='devices')body=devices();
    else body=ProductDetail.view();
    const alerts=Object.entries(errors).filter(([key])=>key!=='object').map(([k,v])=>banner(v)).join('');
    const html=shell(alerts+body);
    if(root._productMarkup!==html||!root.querySelector('.p-shell')){
      const focus=document.activeElement;
      const scrollTop=root.querySelector('.p-stage')?.scrollTop||0;
      const locator=focus&&root.contains(focus)&&[focus.tagName,focus.id,focus.getAttribute('href'),focus.dataset.p,focus.dataset.key,focus.dataset.action];
      root.innerHTML=html;root._productMarkup=html;
      if(scrollTop)root.querySelector('.p-stage').scrollTop=scrollTop;
      if(locator){
        const [tag,key,url,op,value,action]=locator;
        const match=key?document.getElementById(key):[...root.querySelectorAll(tag)].find(e=>url?e.getAttribute('href')===url:action?e.dataset.action===action:op&&e.dataset.p===op&&e.dataset.key===value);
        match?.focus({preventScroll:true});
      }
    }
  }
  const names={attention:'协作提醒',relay:'协作与连接',native:'授权记录',devices:'设备列表',agents:'Agent 目录',object:'所选记录',history:'操作记录'};
  function loads(){
    const endpoints={};
    if(page==='attention')endpoints.attention='/product/attention';
    if(['activity','work','connections','contact','task','agent'].includes(page)&&!(compact&&page==='task'))endpoints.relay='/relay';
    if(['activity','work','grants','grant','contact'].includes(page))endpoints.native='/relay/native';
    if(['agents','agent'].includes(page))endpoints.agents='/product/agents';
    if(page==='devices')endpoints.devices='/devices';
    if(page==='task'&&uuid.test(id))endpoints.object='/relay/tasks/'+enc(id);
    if(page==='approval'&&uuid.test(id)){
      endpoints.object='/relay/native/items/'+enc(id);
      if(tab==='history')endpoints.history='/relay/native/activity?handle='+enc(id);
    }
    return endpoints;
  }
  async function refresh(initial=false){
    const ticket=++sequence, current=()=>version===state.version&&sequence===ticket;
    clearTimeout(timer);
    const endpoints=loads(), entries=Object.entries(endpoints);
    const result=await Promise.allSettled(entries.map(([,url])=>api(url)));
    if(!current())return false;
    if(result.some(r=>r.status==='rejected'&&r.reason.status===401)){
      signedOut();return false;
    }
    if(page==='attention' && result[0]?.status==='fulfilled' && result[0].value.owner_id!==me.id){
      clear();render();return false;
    }
    errors={};
    result.forEach((r,index)=>{
      const [k]=entries[index];
      if(r.status==='fulfilled')models[k]=r.value;
      else{
        const noAccess=[403,404,410].includes(r.reason.status);
        if(noAccess||initial||['object','history','native','attention'].includes(k))delete models[k];
        const source=({relay:'Collaborations and connections',native:'Approvals'})[k]||names[k];
        errors[k]=ui(names[k]+'读取失败。','Couldn’t load '+source+'. ')+r.reason.message+(models[k]?ui(' 正在显示上次读取的内容。',' Showing the last update.'):'');
        if(page==='approval'&&k==='object'&&noAccess)errors[k]='当前账号无权查看，或记录已失效。';
      }
    });
    if(Object.keys(errors).length&&dialog.open&&['task','approval','grant'].includes(page)&&!ProductDetail.current())ProductActions.close();
    flags.loading=false;if(!Object.keys(errors).length)time=new Date();
    draw();
    if(flags.setupMethod&&!errors.agents&&models.agents&&!dialog.open){
      const method=flags.setupMethod;
      delete flags.setupMethod;
      ProductActions.manual(method);
    }
    schedule();return !Object.keys(errors).length;
  }
  function schedule(){
    clearTimeout(timer);const n=version;
    if(page==='attention' && document.hidden)return;
    timer=setTimeout(()=>{if(n!==state.version)return;if(document.hidden||dialog.open||root.contains(document.activeElement)&&document.activeElement.matches('input,textarea,select'))schedule();else refresh();},12000);
  }
  document.addEventListener('visibilitychange',()=>{
    if(page!=='attention'||version!==state.version)return;
    if(document.hidden){clearTimeout(timer);return;}
    if(!dialog.open)refresh();
  });
  function signedOut(){
    resetSession();
    const route=routeInfo();
    if(route.page==='desktop'||route.page==='home'){
      root.innerHTML=desktopWelcome(route.search);
      root.querySelector('h1').focus({preventScroll:true});
      return;
    }
    const options=new URLSearchParams();
    if(page==='agents'&&validClient(route.search.get('client')))options.set('client',route.search.get('client'));
    if(page==='agents'&&isSetupMethod(route.search.get('setup')))options.set('setup',route.search.get('setup'));
    if(compact)options.set('panel','1');
    if(['history','files','access'].includes(tab))options.set('tab',tab);
    const next='/'+page+(id?'/'+enc(id):'')+(options.size?'?'+options:'');
    go(authPath('login',next,!!state.desktop));
  }
  async function open(n,p,k,params){
    version=n;page=['home','desktop'].includes(p)?'activity':p;id=k;compact=page==='panel'||page==='attention'||params.get('panel')==='1';tab=params.get('tab')||'overview';
    if(page==='approval'&&uuid.test(id))id=id.toLowerCase();
    if(page==='panel'&&['task','approval'].some(t=>params.has(t))){
      const kind=params.has('task')?'task':'approval';go('/'+kind+'/'+enc(params.get(kind))+'?panel=1');return;
    }
    flags={loading:true};
    if(p==='agents'&&isSetupMethod(params.get('setup')))flags.setupMethod=params.get('setup');
    errors={};time=null;delete models.object;delete models.history;
    document.body.classList.add('product-mode');document.title=(page==='activity'?ui('动态','Activity'):titles[page])+' · AgentTogether';
    root.innerHTML='<main id="main-content" class="p-loading" role="status">'+ui('正在打开工作区…','Opening workspace…')+'</main>';
    let user;
    try{user=await api('/me');}catch(e){
      if(n!==state.version)return;
      if(e.status===401)signedOut();
      else root.innerHTML='<main id="main-content" class="p-main">'+banner(e.message)+'</main>';
      return;
    }
    if(n!==state.version)return;
    if(p==='desktop'&&params.has('next')){
      const next=safeNext(params,'/desktop');
      if(next!=='/desktop'){location.replace('#'+next);return;}
    }
    if(ownerId!==user.id)clear();
    ownerId=user.id;me=user;state.me=user;
    // Do not retain previous-screen projections on a notification or panel route.
    for(const key of Object.keys(models))delete models[key];
    draw();await refresh(true);
    if(n===state.version){window.scrollTo(0,0);root.querySelector('.p-stage')?.scrollTo(0,0);root.querySelector('.p-activity')?.classList.add('p-arrive');if(!dialog.open)root.querySelector('h1')?.focus({preventScroll:true});}
  }
  function filter(op,v){if(op==='filter')selectedFilter=v;if(op==='person')participant=v;if(op==='order')order=v;draw();}
  function searchWork(value){query=value;const tpl=document.createElement('template');tpl.innerHTML=workList();document.getElementById('p-matches').innerHTML=tpl.content.querySelector('#p-matches').innerHTML;}
  function selectTab(value){tab=value;if(value==='history'&&page==='approval')refresh();else draw();}
  return {open,refresh,clear,leave,handles,safeRoute,g,href,a,control,status,when,rows,row,recordRow,empty,section,heading,banner,label,peer,searchWork,filter,selectTab,models,
    get ctx(){return {page,id,compact,me,tab,errors,version};}, get isProduct(){return !!me&&!!root.querySelector('.p-shell');}};
})();
