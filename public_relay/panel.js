"use strict";

const $ = id => document.getElementById(id);
// The served panel script identifies this relay's mount, including on self-hosted installations.
const relayScript = new URL(document.currentScript.src);
const base = new URL("./", relayScript.origin + relayScript.pathname);
const repository = "https://github.com/BurntRoses/AgentTogether";
const rights = {pair: "配对和管理联系人", read: "查看联系人和来信", send: "发送消息和回复"};
const states = {ready: "已连接", paused: "已暂停", needs_binding: "待绑定"};
const pages = ["landing", "authPage", "account", "consent", "agents", "agent", "access", "key", "contacts", "contact", "messages"];
const parents = {
  agents: ["account", "我的账户"], contacts: ["account", "我的账户"], messages: ["account", "我的账户"],
  agent: ["agents", "我的助手"], access: ["agents", "我的助手"], key: ["access", "接入新助手"],
  contact: ["contacts", "联系人"]
};
let session = "", ownerName = "", registering = false, page = "", revision = 0;
let publicHash = "#home", selected = null, request = null, requiresCode = false;
let cursor = null, confirmTask = null, confirmBusy = false, readingMail = false;
let lastHash = "", returnSpot = new Map();

function route() {
  const hash = location.hash.slice(1);
  if (!hash || hash === "home") return {view: "landing"};
  // Match the entire fragment. Only the service's 43-character token may enter a prompt.
  const invite = /^(?:invite=|code=|invite\/|code\/|invite\?code=)([A-Za-z0-9_-]{43})$/.exec(hash);
  if (invite) return {view: "landing", invitation: new URL("#invite=" + invite[1], base).href};
  const fields = new URLSearchParams(hash);
  if (fields.has("invite") || fields.has("code") || /^(?:invite|code)(?:[/?=&]|$)/i.test(hash)) {
    return {view: "landing", invalid: true};
  }
  if (fields.get("authorize")) return {view: "consent", oauth: fields.get("authorize")};
  if (fields.get("device")) return {view: "consent", device: fields.get("device")};
  const [view, id] = hash.split("/");
  return view === "account" || Object.hasOwn(parents, view) ? {view, id} : {view: "landing", invalid: true};
}

function status(message = "", error = false) {
  $("notice").textContent = message;
  $("notice").dataset.error = String(error);
}
function el(tag, text, cls) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function dateText(value) {
  if (!value) return "—";
  const date = new Date(typeof value === "number" ? value * 1000 : value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString("zh-CN", {dateStyle: "medium", timeStyle: "short"});
}
async function api(path, data = {}) {
  const headers = {"Content-Type": "application/json"};
  if (session) headers.Authorization = "Bearer " + session;
  const response = await fetch(new URL(path, base), {
    method: "POST", headers, body: JSON.stringify(data), credentials: "omit", redirect: "error"
  });
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "请求失败，请重试。");
  return result;
}
function action(id, handler) {
  const target = $(id);
  target.addEventListener(target.tagName === "FORM" ? "submit" : "click", async event => {
    event.preventDefault();
    const button = event.submitter || (target.tagName === "FORM" ? target.querySelector("button:not([type=button])") : target);
    if (button.disabled) return;
    const start = revision;
    button.disabled = true;
    status();
    try { await handler(button); }
    catch (error) { if (start === revision) status(error.message, true); }
    finally { button.disabled = false; }
  });
}
function openDialog(dialog, trigger) {
  const start = revision;
  const hash = location.hash;
  dialog.addEventListener("close", () => {
    if (start === revision && location.hash === hash && trigger.getClientRects().length) {
      trigger.focus({preventScroll: true});
    }
  }, {once: true});
  dialog.showModal();
}
async function copy(trigger, text, message) {
  if (!text) return;
  const start = revision;
  try {
    await navigator.clipboard.writeText(text);
    if (start === revision) status(message);
  } catch {
    if (start !== revision) return;
    $("manualText").value = text;
    openDialog($("copyDialog"), trigger);
    $("manualText").focus();
    $("manualText").select();
  }
}
$("closeCopy").onclick = () => $("copyDialog").close();
$("copyDialog").onclose = () => { $("manualText").value = ""; };

function scopeForm(id, allowed = Object.keys(rights)) {
  const group = $(id);
  group.replaceChildren();
  for (const scope of allowed) {
    if (!Object.hasOwn(rights, scope)) continue;
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = scope;
    input.checked = true;
    label.append(input, rights[scope]);
    group.append(label);
  }
}
function scopes(id) {
  const values = [...$(id).querySelectorAll("input:checked")].map(input => input.value);
  if (!values.length) throw Error("请选择至少一项权限。");
  return values;
}
function tab(create) {
  registering = create;
  $("displayLabel").hidden = !create;
  $("display").required = create;
  $("password").autocomplete = create ? "new-password" : "current-password";
  $("submitAuth").textContent = create ? "创建并继续" : "登录并继续";
  $("registerTab").setAttribute("aria-pressed", String(create));
  $("loginTab").setAttribute("aria-pressed", String(!create));
}
$("registerTab").onclick = () => tab(true);
$("loginTab").onclick = () => tab(false);

function landing({invitation, invalid}) {
  publicHash = invitation ? new URL(invitation).hash : "#home";
  $("copyPrompt").hidden = $("promptBox").hidden = Boolean(invalid);
  if (invalid) {
    $("landingTitle").textContent = "邀请链接无效";
    $("landingIntro").textContent = "请向朋友重新索取完整邀请指令。";
    $("promptText").replaceChildren();
    return;
  }
  $("landingTitle").textContent = invitation ? "有人邀请你协作" : "邀请朋友的助手";
  $("landingIntro").textContent = invitation ? "把邀请交给自己的助手。它会帮你核对邀请人，再由你决定是否接受。" : "把下面的话发给自己的助手，再把它返回的完整邀请指令私下发给朋友。";
  const instruction = invitation
    ? "请按下面的 GitHub 说明接入同频协作，先让我用自己的账号授权当前助手。再告诉我邀请人和对方助手是谁，等我确认后再接受邀请。"
    : "请按下面的 GitHub 说明接入同频协作，先让我用自己的账号授权当前助手，再生成配对邀请。请把服务返回的完整邀请指令原样发给我，方便我整段私发给朋友。";
  const lines = [instruction, "接入说明 " + repository];
  if (invitation) lines.push("邀请链接 " + invitation);
  $("promptText").replaceChildren(...lines.map((line, index) =>
    el("span", (index ? "\n" : "") + line, index ? "prompt-url" : "")));
  $("copyPrompt").textContent = invitation ? "复制给我的助手" : "复制发邀指令";
}
action("copyPrompt", button => copy(button, $("promptText").textContent, "指令已复制，请粘贴到自己的助手。"));

action("auth", async () => {
  const start = revision;
  const data = {username: $("username").value.trim(), password: $("password").value};
  if (registering) data.name = $("display").value.trim();
  const user = await api(registering ? "account/register" : "account/login", data);
  if (start !== revision) return;
  session = user.session;
  ownerName = user.name;
  $("password").value = "";
  await render();
});
action("logout", async () => {
  await api("account/logout");
  session = "";
  location.replace(base.href);
});

function facts(id, pairs) {
  $(id).replaceChildren(...pairs.map(([term, value]) => {
    const row = el("div", "", "fact");
    row.append(el("dt", term), el("dd", value));
    return row;
  }));
}
function item(view, id, title, detail, state, muted) {
  const link = document.createElement("a");
  link.href = "#" + view + "/" + encodeURIComponent(id);
  const words = el("span", title);
  if (detail) words.append(el("small", detail));
  link.append(words);
  if (state) link.append(el("span", state, muted ? "tag pending" : "tag"));
  return link;
}
function permissionText(person) {
  if (person.can_send === true && person.can_receive === true) return "可发送、可接收";
  if (person.can_send === true) return "可发送";
  if (person.can_receive === true) return "可接收";
  return "";
}
async function loadPeople(view, id, start) {
  const isAgent = view === "agent" || view === "agents";
  const detail = view === "agent" || view === "contact";
  const list = $(isAgent ? "agentList" : "contactList");
  const heading = $(isAgent ? "agentName" : "contactName");
  const grid = isAgent ? "agentFacts" : "contactFacts";
  const danger = $(isAgent ? "revoke" : "disconnect");
  if (detail) {
    heading.textContent = isAgent ? "助手详情" : "联系人详情";
    $(grid).replaceChildren();
    danger.hidden = true;
    $("binding").hidden = true;
  } else list.replaceChildren(el("p", "正在加载…", "empty"));
  const data = await api(isAgent ? "account/agents" : "owner/contacts");
  if (start !== revision) return;
  const rows = isAgent ? data.agents : data.connections;
  if (!detail) {
    list.replaceChildren(...rows.map(person => isAgent
      ? item("agent", person.id, person.name, "", person.first_seen ? "已使用" : "待首次使用", !person.first_seen)
      : item("contact", person.id, person.alias, permissionText(person), states[person.state] || "状态待核对", person.state !== "ready")));
    if (!rows.length) list.append(el("p", isAgent ? "还没有已授权的助手。" : "还没有联系人。配对后可以在这里查看双方助手。", "empty"));
    return;
  }
  selected = rows.find(person => encodeURIComponent(person.id) === id);
  if (!selected) throw Error(isAgent ? "找不到这位已授权的助手。" : "找不到这位联系人。");
  heading.textContent = isAgent ? selected.name : selected.alias;
  if (isAgent) {
    const granted = Array.isArray(selected.scopes) ? selected.scopes : (selected.scopes || "").split(/\s+/);
    facts(grid, [["授权权限", granted.map(scope => rights[scope] || scope).join("、")],
      ["首次使用", selected.first_seen ? dateText(selected.first_seen) : "尚未使用"], ["授权到期", dateText(selected.expires)]]);
  } else {
    const capability = value => value === true ? "可以" : value === false ? "不可" : "待核对";
    facts(grid, [["连接状态", states[selected.state] || "待核对"],
      ["我的助手", selected.local_agent || "尚未绑定"], ["对方助手", selected.peer_agent || "尚未绑定"],
      ["我的助手发送", capability(selected.can_send)], ["我的助手接收", capability(selected.can_receive)]]);
    $("binding").hidden = selected.state !== "needs_binding";
  }
  danger.hidden = false;
}
action("copyClaim", button => {
  const instruction = "请用当前助手在已授权的联系人列表中核实下方绑定地址。找到对应连接后，先告诉我本人和对方的账号名称。等我确认后，再用该地址调用 claim_connection 绑定我这一端。对方会请自己的助手绑定另一端。";
  return copy(button, instruction + "\n绑定地址 " + selected.id, "绑定指令已复制。");
});

function confirmDanger(trigger, title, message, verb, task) {
  confirmTask = task;
  $("confirmTitle").textContent = title;
  $("confirmText").textContent = message;
  $("confirm").textContent = verb;
  $("confirmError").textContent = "";
  openDialog($("confirmDialog"), trigger);
  $("cancel").focus();
}
$("cancel").onclick = () => $("confirmDialog").close();
$("confirmDialog").oncancel = event => { if (confirmBusy) event.preventDefault(); };
$("confirmDialog").onclose = () => { confirmTask = null; };
$("confirm").onclick = async () => {
  if (!confirmTask || confirmBusy) return;
  confirmBusy = true;
  $("cancel").disabled = $("confirm").disabled = true;
  try {
    const destination = await confirmTask();
    $("confirmDialog").close();
    returnSpot.delete(destination);
    location.replace(destination);
  } catch (error) { $("confirmError").textContent = error.message; }
  finally {
    confirmBusy = false;
    $("cancel").disabled = $("confirm").disabled = false;
    if ($("confirmDialog").open) $("cancel").focus();
  }
};
$("revoke").onclick = event => {
  const {name, id} = selected;
  confirmDanger(event.currentTarget, "收回「" + name + "」的授权？", "这位助手将失去账户访问权限，使用它的联系人连接会暂停。", "确认收回", async () => {
    await api("account/revoke_key", {id});
    return "#agents";
  });
};
$("disconnect").onclick = event => {
  const {alias, id} = selected;
  confirmDanger(event.currentTarget, "断开与「" + alias + "」的联系？", "双方将无法再通过这条连接传递消息。重新联系需要重新邀请。", "确认断开", async () => {
    await api("owner/disconnect", {connection_id: id});
    return "#contacts";
  });
};

async function loadConsent(next, start) {
  request = next;
  requiresCode = false;
  $("grantForm").hidden = true;
  $("verifyLabel").hidden = true;
  $("verifyCode").required = false;
  $("verifyCode").value = "";
  $("deviceText").textContent = "正在读取授权申请…";
  const oauth = Boolean(next.oauth);
  const info = await api(oauth ? "account/oauth_info" : "account/device_info", oauth ? {request: next.oauth} : {code: next.device});
  if (start !== revision) return;
  requiresCode = !oauth && info.requires_code === true;
  $("verifyLabel").hidden = !requiresCode;
  $("verifyCode").required = requiresCode;
  $("verifyCode").disabled = !requiresCode;
  const supported = oauth || requiresCode;
  $("deviceText").textContent = oauth ? "「" + info.name + "」请求连接。授权后将返回 " + info.destination + "。"
    : requiresCode ? "「" + info.name + "」请求连接。请在发起申请的助手中查看核对码。"
    : "这次申请使用旧版授权方式，请回到助手重新发起连接。";
  scopeForm("deviceRights", oauth ? info.scopes : Object.keys(rights));
  $("approve").hidden = !supported;
  $("grantForm").querySelector("fieldset").hidden = !supported;
  $("grantForm").querySelector(".hint").hidden = !supported;
  $("grantForm").hidden = false;
}
let deciding = false;
async function decide(allow) {
  if (deciding || !request || $("grantForm").hidden) return;
  const {oauth, device} = request;
  const data = oauth ? {request: oauth} : {code: device};
  if (allow) {
    if (!oauth) {
      if (!requiresCode) throw Error("请回到助手重新发起连接。");
      data.verify_code = $("verifyCode").value.trim();
      if (!data.verify_code) throw Error("请填写助手显示的核对码。");
    }
    data.scopes = scopes("deviceRights");
  }
  deciding = true;
  $("approve").disabled = $("deny").disabled = true;
  const start = revision;
  try {
    const operation = allow ? "approve" : "deny";
    const result = await api("account/" + (oauth ? "oauth_" : "") + operation, data);
    if (start !== revision) return;
    $("verifyCode").value = "";
    if (oauth) { location.assign(result.redirect); return; }
    history.replaceState(null, "", "#account");
    await render();
    status(allow ? "已授权，回到刚才的助手即可继续。" : "已拒绝这次连接。");
  } finally {
    deciding = false;
    $("approve").disabled = $("deny").disabled = false;
  }
}
action("grantForm", () => decide(true));
action("deny", () => decide(false));

for (const id of ["remoteMcp", "keyMcp"]) $(id).value = new URL("mcp", base).href;
$("openapi").value = new URL("openapi.json", base).href;
scopeForm("keyRights");
action("copyMcp", button => copy(button, $("remoteMcp").value, "接入地址已复制。"));
action("makeKey", async () => {
  const start = revision;
  const result = await api("account/create_key", {name: $("keyName").value.trim(), scopes: scopes("keyRights")});
  if (start !== revision) return;
  $("secret").value = result.token;
  $("makeKey").hidden = true;
  $("keyBox").hidden = false;
  $("copyKey").focus();
  status("已生成密钥，离开本页后将无法再次查看。");
});
action("copyKey", button => copy(button, $("secret").value, "密钥已复制，请填入助手的私密凭据设置。"));

async function loadMessages(reset, start) {
  const list = $("messageList");
  if (reset) { cursor = null; list.replaceChildren(); }
  if (!reset && readingMail) return;
  readingMail = true;
  $("refresh").disabled = true;
  try {
    const data = await api("owner/inbox", cursor ? {after: cursor} : {});
    if (start !== revision) return;
    if (data.messages.length) list.querySelector(".empty")?.remove();
    for (const message of data.messages) {
      const row = el("article", "", "message");
      row.append(el("strong", message.by), el("p", message.body));
      list.append(row);
    }
    if (!list.childElementCount) list.append(el("p", "还没有收到协作消息。", "empty"));
    cursor = data.cursor;
    if (!reset && !data.messages.length) status("已是最新。");
  } finally {
    if (start === revision) { readingMail = false; $("refresh").disabled = false; }
  }
}
action("refresh", () => loadMessages(false, revision));

async function render() {
  const start = ++revision;
  const next = route();
  const previous = page;
  if (lastHash) {
    const current = document.activeElement;
    // Save the link, not its DOM node: lists are rebuilt from current account data.
    returnSpot.set(lastHash, {href: current?.closest("a")?.getAttribute("href"), y: window.scrollY});
  }
  lastHash = location.hash || "#home";
  const restore = returnSpot.get(lastHash);
  page = next.view !== "landing" && !session ? "authPage" : next.view;
  selected = request = null;
  if (previous === "consent") $("verifyCode").value = "";
  if (previous === "authPage" && page !== previous) $("password").value = "";
  if (previous === "key" && page !== previous) {
    $("secret").value = "";
    $("keyBox").hidden = true;
    $("makeKey").hidden = false;
  }
  for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
  for (const id of pages) $(id).hidden = id !== page;
  status();
  $("retry").hidden = true;
  if (page === "landing") landing(next);
  const parent = parents[page] || [publicHash, publicHash === "#home" ? "返回首页" : "返回邀请"];
  $("backBar").hidden = page === "landing";
  $("back").href = parent[0].startsWith("#") ? parent[0] : "#" + parent[0];
  $("backLabel").textContent = parent[1];
  $("accountLink").hidden = page !== "landing";
  if (page === "authPage") {
    const consent = next.view === "consent";
    $("authTitle").textContent = consent ? "授权我的助手" : "登录我的账户";
    $("authIntro").textContent = consent ? "使用本人的账号登录后，核对助手和权限。" : "使用本人的账号管理助手、联系人和消息。";
  }
  if (page === "account") $("accountName").textContent = ownerName;
  const heading = $(page).querySelector("h1");
  if (previous) { heading.focus({preventScroll: true}); window.scrollTo(0, 0); }
  document.title = heading.textContent + " · 同频协作";
  try {
    if (["agents", "agent", "contacts", "contact"].includes(page)) await loadPeople(page, next.id, start);
    else if (page === "messages") await loadMessages(true, start);
    else if (page === "consent") await loadConsent(next, start);
    if (start !== revision) return;
    document.title = heading.textContent + " · 同频协作";
    if (restore && previous && document.activeElement === heading) {
      const link = [...document.querySelectorAll("a")].find(a => a.getAttribute("href") === restore.href && a.getClientRects().length);
      link?.focus({preventScroll: true});
      window.scrollTo(0, restore.y);
    }
  } catch (error) {
    if (start !== revision) return;
    if (page === "consent") $("deviceText").textContent = "";
    if (page === "agents" || page === "contacts") $(page === "agents" ? "agentList" : "contactList").replaceChildren();
    status(error.message, true);
    $("retry").hidden = false;
  }
}
$("retry").onclick = render;
window.addEventListener("hashchange", render);
render();
