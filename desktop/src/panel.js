'use strict';
const $=id=>document.getElementById(id);
const labels={requested:'待接单',accepted:'执行中',pending_approval:'待批准发送',pending_execution:'待批准执行',result_available:'结果待确认',result_unavailable:'结果访问受限',submitted:'待验收',blocked:'遇到阻塞',failed:'执行异常',completed:'已完成',dispatched:'已送达',revoked:'已撤销',cancelled:'已取消',rejected:'已拒绝',denied:'已拒绝',expired:'已过期',paused:'已暂停',active:'生效中'};
let state, settings=false, rowKey='', optionKey='', agentKey='';
function el(tag,txt){const n=document.createElement(tag);n.textContent=txt;return n;}
function opt(value,title){const n=el('option',title);n.value=value;return n;}
function preferences(on){settings=on;$('prefs').hidden=!on;$('activity').hidden=on;$('settings').textContent=on?'返回':'设置';$('settings').setAttribute('aria-expanded',String(on));}
async function act(name,value){$('error').textContent='';try{const s=await desktop.act(name,value);render(s);return true;}catch(e){$('error').textContent=e.message.replace(/^Error invoking remote method '[^']+': Error: /,'');return false;}}
function render(s){state=s;$('state').textContent=s.status+(s.updated?' · '+new Date(s.updated).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'})+' 更新':'');$('hint').textContent=s.hint;
  if(document.activeElement!==$('origin'))$('origin').value=s.origin;$('origin').disabled=s.paired;$('address').querySelector('button').disabled=s.paired;
  $('unbound').hidden=s.paired;$('bound').hidden=!s.paired;$('pairState').textContent=s.status;$('retryBinding').hidden=!s.retryBinding;$('level').value=s.level;$('quiet').checked=s.quiet;$('shortcut').checked=s.shortcut;
  const options=JSON.stringify(s.choices);if(options!==optionKey){optionKey=options;$('scope').replaceChildren(opt('','选择一项协作'),opt('all','我的全部协作'),...s.choices.map(r=>opt(r.route,r.title)));}
  $('scope').value=s.all?'all':s.selected;$('scope').disabled=!s.paired;
  const key=JSON.stringify([s.rows,s.online]);if(key!==rowKey){rowKey=key;$('rows').replaceChildren(...s.rows.map(r=>{const line=el('div','');line.className='row';const item=el('button','');item.className='item';item.append(el('strong',r.title),el('small',labels[r.status]||r.status));item.disabled=!s.online;item.onclick=()=>act('open',r.route);
    const mute=el('button',r.muted?'已静音':'静音');mute.className='mute';mute.setAttribute('aria-pressed',String(r.muted));mute.setAttribute('aria-label',`${mute.textContent} · ${r.title}`);mute.onclick=()=>act('mute',r.route);line.append(item,mute);return line;}));}
  $('empty').textContent=s.rows.length?'':!s.paired?'在控制中心登录，再到设置配对这台电脑。':!s.all&&!s.selected?'选择要跟进的协作，或查看全部协作。':!s.online?'连接后可查看当前协作。':'暂时没有可查看的协作。';
  const agents=JSON.stringify([s.agents,s.mutedAgents]);if(agents!==agentKey){agentKey=agents;$('agents').replaceChildren(...s.agents.map(a=>{const l=el('label','');l.className='check';const c=el('input','');c.type='checkbox';c.checked=s.mutedAgents.includes(a.id);c.onchange=()=>act('muteAgent',a.id);l.append(c,document.createTextNode(`静音 ${a.name}`));return l;}));}
}
$('settings').onclick=()=>preferences(!settings);$('home').onclick=()=>act('home');$('scope').onchange=e=>act('scope',e.target.value);
$('pair').onclick=async()=>{if(await act('pair'))preferences(false);};$('redeem').onsubmit=async e=>{e.preventDefault();const code=$('code').value;$('code').value='';if(await act('pair',code))preferences(false);};
$('address').onsubmit=e=>{e.preventDefault();act('origin',$('origin').value.trim());};$('level').onchange=e=>act('level',e.target.value);
for(const k of ['quiet','shortcut'])$(k).onchange=e=>act(k,e.target.checked).then(ok=>{if(!ok)render(state);});
$('retryBinding').onclick=event=>{if(event.isTrusted)act('reconnect');};
$('unlink').onclick=()=>{$('confirm').returnValue='';$('confirm').showModal();};$('confirm').onclose=()=>{if($('confirm').returnValue==='remove')act('unlink');};
$('keyName').textContent=navigator.platform.includes('Mac')?'⌘ ⇧ Space':'Ctrl Shift Space';document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('confirm').open){if(settings)preferences(false);else act('hide');}});
desktop.onPreferences(()=>preferences(true));
desktop.changed(render);desktop.get().then(render);
