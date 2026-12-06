// 桌面和手机尺寸各自登录独立的合成账号，全部用户操作经过页面。
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const [base, reportPath, screenshotDir] = process.argv.slice(2);
const origin = new URL(base);
assert.equal(origin.hostname, '127.0.0.1');
assert.notEqual(origin.port, '8765');
const searchPaths = [
  process.cwd(),
  ...((process.env.NODE_PATH || '').split(path.delimiter).filter(Boolean)),
  path.join(os.homedir(), '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules')
];
const {chromium} = require(require.resolve('playwright', {paths: searchPaths}));
const runId = crypto.randomUUID().slice(0, 8);
const password = crypto.randomBytes(18).toString('hex');
const hidden = new Set([password]);
const evidence = {browser: '', screenshots: [], steps: [], issues: [], results: {}};
let current = '启动浏览器';
let browser;
const contexts = [];
const accounts = {};

function redact(value) {
  let s = String(value);
  for (const secret of hidden) s = s.split(secret).join('[已隐去]');
  return s.replace(/([?&#](?:invite|code|join)=)[^\s&#)]+/gi, '$1[已隐去]')
    .replace(/(\/api\/invites\/)[\w-]+/g, '$1[已隐去]');
}

async function person(device, options, name) {
  const context = await browser.newContext({locale: 'zh-CN', timezoneId: 'Asia/Singapore', ...options});
  contexts.push(context);
  await context.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.protocol === 'data:' || url.origin === origin.origin) return route.continue();
    evidence.issues.push('外部浏览器请求 ' + url.origin);
    return route.abort();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(6500);
  page.on('pageerror', e => evidence.issues.push(redact(e.message)));
  page.on('response', r => { if (r.status() >= 500) evidence.issues.push('服务响应 ' + r.status() + ' ' + redact(new URL(r.url()).pathname)); });
  accounts[device] = {device, name, username: 'ui_' + device + '_' + runId, page};
  return accounts[device];
}

async function step(label, action) {
  current = label;
  const detail = await action();
  evidence.steps.push({time: new Date().toISOString(), action: label, ...detail});
}

async function shot(person, key, label, masks = []) {
  const page = person.page;
  await page.evaluate(async () => {
    await document.fonts.ready;
    await Promise.all([...document.images].map(image => image.decode().catch(() => null)));
  });
  const dimensions = await page.evaluate(() => ({
    viewport: innerWidth,
    height: innerHeight,
    content: document.documentElement.scrollWidth,
    body: document.body.scrollWidth
  }));
  assert.ok(Math.max(dimensions.content, dimensions.body) <= dimensions.viewport + 1,
    label + ' 页面超出视口 ' + JSON.stringify(dimensions));
  const file = person.device + '-' + key + '.png';
  await page.screenshot({path: path.join(screenshotDir, file), mask: masks, maskColor: '#c8ccc8', animations: 'disabled'});
  evidence.screenshots.push({file:'artifacts/screenshots/' + file, label, time:new Date().toISOString(), ...dimensions});
}

async function main() {
  browser = await chromium.launch({channel: process.env.ACCEPTANCE_BROWSER_CHANNEL || 'chrome', headless:true});
  evidence.browser = 'Chrome ' + browser.version();
  const desktop = await person('desktop', {viewport: {width:1440,height:960}}, '林禾');
  const phone = await person('mobile', {viewport: {width:390,height:844},isMobile:true,hasTouch:true,deviceScaleFactor:1}, '徐宁');
  await browserFlow(desktop, phone);
  assert.equal(evidence.issues.length, 0, '页面错误或资源请求异常');
  evidence.results.A12 = {status:'PASS',detail:'两个独立 Chrome 会话以桌面和手机宽度互换创建、受邀加入、查看同一计划的角色。'};
}

main().catch(error => {
  evidence.results.A12 = {status:'FAIL',detail:current + '：' + redact(error.message).split('\n').slice(0,4).join(' ')};
}).finally(async ()=>{
  for (const ctx of contexts) await ctx.close();
  if (browser) await browser.close();
  fs.writeFileSync(reportPath, JSON.stringify(evidence, null, 2));
  if (evidence.results.A12?.status !== 'PASS') process.exitCode = 1;
});

async function register(person, join) {
  const p = person.page;
  if (join) await p.getByRole('link', {name:'注册新账号', exact:true}).click();
  await p.getByLabel('怎么称呼你').fill(person.name);
  await p.getByLabel('用户名').fill(person.username);
  await p.getByLabel('密码').fill(password);
  await p.getByRole('button',{name:'创建账号',exact:true}).click();
}

async function navigateSpaces(person) {
  const p = person.page;
  const nav = person.device === 'desktop' ? p.getByRole('navigation',{name:'主要导航'})
                                          : p.getByRole('navigation',{name:'移动导航'});
  await nav.getByRole('link',{name:person.device === 'desktop' ? '我的空间' : '空间',exact:true}).click();
  await p.getByRole('heading',{name:'我的空间',exact:true}).waitFor();
}

async function responseAfter(page, method, pathMatches, action) {
  const [response] = await Promise.all([
    page.waitForResponse(r => r.request().method() === method && pathMatches.test(new URL(r.url()).pathname),
      {timeout:7500}),
    action()
  ]);
  assert.ok(response.ok(),method+' '+redact(new URL(response.url()).pathname)+' 返回 '+response.status());
  return response.json();
}

async function createRoom(person, name) {
  const p = person.page;
  await p.getByLabel('空间名称').fill(name);
  await shot(person,'create','填写创建空间表单');
  const created = await responseAfter(p, 'POST', /^\/api\/spaces$/,
    () => p.getByRole('button',{name:'创建并邀请',exact:true}).click());
  assert.equal(created.name,name);
  return created;
}

async function join(person, owner, room, url, firstTime) {
  const p = person.page;
  if (firstTime) {
    await p.goto(url);
    await register(person, true);
  } else {
    await navigateSpaces(person);
    await p.getByRole('link',{name:'接受邀请',exact:true}).click();
    await p.getByLabel('邀请链接或邀请码').fill(url);
    await p.getByRole('button',{name:'查看邀请',exact:true}).click();
  }
  await p.getByRole('heading',{name:'加入「'+room.name+'」',exact:true}).waitFor();
  const form = p.locator('form[data-form="join"]');
  await form.getByText(person.name,{exact:true}).waitFor();
  await p.getByText(owner.name + ' 邀请你加入', {exact:false}).waitFor();
  await shot(person,'join','独立账号核对邀请人、空间和当前身份');
  const joined = await responseAfter(p,'POST',/^\/api\/join$/,
    () => p.getByRole('button',{name:'以此身份加入',exact:true}).click());
  assert.equal(joined.id,room.id);
  await p.getByRole('heading',{name:room.name,exact:true}).waitFor();
}

async function verifyPlan(person, room, title) {
  const r = await person.page.request.get(base+'/api/spaces/'+room.id+'/plan');
  assert.ok(r.ok());
  const matches = (await r.json()).items.filter(item => item.title === title);
  assert.equal(matches.length,1);
  return matches[0];
}

async function browserFlow(desktop, phone) {
  for (const person of [desktop,phone]) {
    await step(person.device+' 首页',async()=>{
      const p = person.page;
      await p.goto(base);
      await p.locator('.hero .primary').filter({hasText:'连接自己的助手'}).waitFor();
      await shot(person,'home','中文首页和主操作');
    });
  }
  await step('桌面注册并创建空间', async()=>{
    await desktop.page.getByRole('link',{name:'创建空间',exact:true}).click();
    await register(desktop,false);
  });
  for (const [owner, guest, roomName, title, firstTime] of [
    [desktop, phone, '周末书店见', '周六下午四点逛书店', true],
    [phone, desktop, '邻里散步', '周日下午河边散步', false]
  ]) {
    if (!firstTime) {
      await step('手机从空间列表发起创建', async()=>{
        await navigateSpaces(owner);
        await owner.page.getByRole('link',{name:'创建空间',exact:true}).click();
      });
    }
    let room, url;
    await step(owner.device+' 创建并取得邀请', async()=>{
      room = await createRoom(owner,roomName);
      url = await readInvitation(owner);
      return {space_id:room.id,name:room.name};
    });
    await step(guest.device+' 通过邀请加入', async()=>{
      await join(guest,owner,room,url,firstTime);
      return {space_id:room.id};
    });
    await step(owner.device+' 提议、另一端确认、双方核对版本', async()=>{
      return sharedPlan(owner,guest,room,title);
    });
    if (firstTime) await step('桌面私信、手机回复', () => messages(owner, guest, room));
  }
  await step('查看明确标记的合成演示', async()=>{
    const demo = await person('demo',{viewport:{width:1440,height:960}},'演示访客');
    await demo.page.goto(base);
    await demo.page.getByRole('button',{name:'体验演示',exact:true}).click();
    await demo.page.getByRole('heading',{name:'周末一起去',exact:true}).waitFor();
    await demo.page.getByText('合成演示',{exact:true}).first().waitFor();
    await shot(demo,'space','新建隔离的合成演示');
    await demo.page.getByRole('navigation',{name:'主要导航'}).getByRole('link',{name:'连接我的 Agent'}).click();
    await demo.page.getByText('待核验',{exact:true}).waitFor();
    await shot(demo,'connection','连接页面标明真实平台待核验');
  });
}

async function readInvitation(owner) {
  const p = owner.page;
  const dialog = p.getByRole('dialog',{name:'邀请成员'});
  await dialog.waitFor();
  const inviteField = dialog.getByLabel('邀请链接',{exact:true});
  if (!(await inviteField.count())) {
    await dialog.getByRole('button',{name:'生成邀请链接',exact:true}).click();
  }
  const url = await inviteField.inputValue();
  const code = await dialog.locator('.invite-code code').innerText();
  hidden.add(code);
  hidden.add(url);
  assert.equal(new URL(url).origin,base);
  await shot(owner,'invite','已生成限时邀请，链接及邀请码已遮盖',[inviteField,dialog.locator('.invite-code code')]);
  await dialog.getByRole('button',{name:'关闭',exact:true}).click();
  return url;
}

async function sharedPlan(owner, guest, room, title) {
  const p = owner.page;
  await p.getByRole('button',{name:'添加计划',exact:true}).click();
  const dialog = p.getByRole('dialog',{name:'添加计划'});
  await dialog.getByLabel('计划名称').fill(title);
  await dialog.getByLabel('细节（选填）').fill('在正门碰面，出发前看看天气。');
  const created = await responseAfter(p,'POST',/\/plan$/,() => dialog.getByRole('button',{name:'添加建议'}).click());
  assert.equal(created.status,'proposed');
  const q = guest.page;
  await q.reload();
  const card = person => person.page.locator('.item-card').filter({has:person.page.getByRole('heading',{name:title,exact:true})});
  const otherCard = card(guest);
  await otherCard.getByText('待确认',{exact:true}).waitFor();
  await otherCard.getByText('第 '+created.revision+' 版',{exact:false}).waitFor();
  assert.deepEqual(await verifyPlan(guest,room,title),created);
  const confirmed = await confirmOnPage(guest, otherCard);
  assert.equal(confirmed.status,'confirmed');
  assert.equal(confirmed.source,'human');
  assert.equal(confirmed.by,guest.name);
  assert.ok(confirmed.revision>created.revision);
  for (const viewer of [owner,guest]) {
    await viewer.page.reload();
    await card(viewer).getByText('已确认',{exact:true}).waitFor();
    const version = card(viewer).getByText(guest.name+' · 本人确认 · 第 '+confirmed.revision+' 版',{exact:false});
    await version.waitFor();
    await version.scrollIntoViewIfNeeded();
    assert.deepEqual(await verifyPlan(viewer,room,title),confirmed);
    await shot(viewer, viewer===owner?'created-plan':'joined-plan', '同一计划、确认人和版本');
  }
  return {space_id:room.id,item_id:confirmed.id,proposed_revision:created.revision,confirmed_revision:confirmed.revision,
          confirmed_by:confirmed.by,desktop_revision:confirmed.revision,mobile_revision:confirmed.revision};
}

async function messages(desktop, phone, room) {
  const marker = 'UI-'+crypto.randomUUID().slice(0,8);
  const message = '周六书店门口见。'+marker, reply='收到，我会准时到。'+marker;
  const p=desktop.page,q=phone.page;
  await p.getByRole('link',{name:'消息与动态',exact:true}).click();
  await p.getByLabel('发送给').selectOption({label:phone.name+'（私信）'});
  await p.getByLabel('消息内容').fill(message);
  const first=await responseAfter(p,'POST',/\/messages$/,()=>p.getByRole('button',{name:'发送消息'}).click());
  await q.getByRole('link',{name:'消息与动态',exact:true}).click();
  const received=q.locator('article.message').filter({has:q.getByText(message,{exact:true})});
  await received.getByText('服务已接收 · 暂无已读回执',{exact:true}).waitFor();
  await received.getByRole('button',{name:'回复',exact:true}).click();
  await q.getByLabel('消息内容').fill(reply);
  const back=await responseAfter(q,'POST',/\/messages$/,()=>q.getByRole('button',{name:'发送消息'}).click());
  assert.equal(back.reply_to,first.id);
  assert.equal(back.source,'human');
  for(const person of [desktop,phone]){
    await person.page.reload();
    const lastReply = person.page.locator('article.message').getByText(reply,{exact:true});
    await lastReply.waitFor();
    await lastReply.scrollIntoViewIfNeeded();
    await shot(person,'messages','同一段私信与引用回复');
  }
  return {space_id:room.id,random_id:marker,message_id:first.id,reply_id:back.id};
}

async function confirmOnPage(person, card) {
  await card.getByRole('button',{name:'确认计划',exact:true}).click();
  const dialog = person.page.getByRole('dialog',{name:'确认这项计划？'});
  return responseAfter(person.page,'PATCH',/\/plan\/[^/]+$/,
    () => dialog.getByRole('button',{name:'确认计划',exact:true}).click());
}
