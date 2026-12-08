"use strict";

const $ = id => document.getElementById(id);
// The served panel script identifies this relay's mount, including on self-hosted installations.
const relayScript = new URL(document.currentScript.src);
const base = new URL("./", relayScript.origin + relayScript.pathname);
const rights = {pair: "配对和管理联系人", read: "查看联系人和来信", send: "发送消息和回复"};
const states = {ready: "已连接", paused: "已暂停", needs_binding: "待绑定"};
const pages = ["landing", "authPage", "account", "recover", "recoveryIssue", "resumeConsent", "consent", "connected", "agents", "access", "key", "contacts", "contact", "messages"];
const parents = {
  resumeConsent: ["account", "我的账户"],
  recoveryIssue: ["account", "我的账户"],
  agents: ["account", "我的账户"], contacts: ["account", "我的账户"], messages: ["account", "我的账户"],
  agent: ["agents", "我的助手"], access: ["agents", "我的助手"], key: ["access", "接入新助手"],
  contact: ["contacts", "我的连接"]
};
let session = "", ownerName = "", registering = false, page = "", revision = 0;
let publicHash = "#home", selected = null, request = null, requiresCode = false;
let cursor = null, confirmTask = null, confirmBusy = false, readingMail = false;
let lastHash = "", returnSpot = new Map();
let loginReturn = "#account", passwordReset = false;
const presets = {robot: "机器人", terminal: "终端", spark: "星芒", book: "书本", orbit: "行星", leaf: "叶片", compass: "罗盘", layers: "叠层"};
let contactReturn = "#contacts";

// A full navigation discards the owner session. Transfer only the request into an existing tab.
function authorization(hash) {
  const match = /^#(device|authorize)=([A-Za-z0-9_-]{43})$/.exec(hash);
  if (!match) return null;
  return match[1] === "device" ? {view: "consent", device: match[2]} : {view: "consent", oauth: match[2]};
}
function route() {
  const hash = location.hash.slice(1);
  if (!hash || hash === "home" || hash === "external") return {view: "landing"};
  if (hash === "recover") return {view: session ? "account" : "recover"};
  if (hash === "connected" && history.state?.assistantApproved === true) return {view: "connected"};
  // Match the entire fragment. Only the service's 43-character token may enter a prompt.
  const invite = /^(?:invite=|code=|invite\/|code\/|invite\?code=)([A-Za-z0-9_-]{43})$/.exec(hash);
  if (invite) return {view: "landing", invitation: new URL("#invite=" + invite[1], base).href};
  const fields = new URLSearchParams(hash);
  if (fields.has("invite") || fields.has("code") || /^(?:invite|code)(?:[/?=&]|$)/i.test(hash)) {
    return {view: "landing", invalid: true};
  }
  if (fields.has("authorize") || fields.has("device")) {
    return authorization(location.hash) || {view: "landing", invalid: true, badConsent: true};
  }
  const [view, id, agentId] = hash.split("/");
  return view === "account" || Object.hasOwn(parents, view) ? {view, id, agentId} : {view: "landing", invalid: true};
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
  const ownerSession = session;
  const headers = {"Content-Type": "application/json"};
  if (session) headers.Authorization = "Bearer " + session;
  const response = await fetch(new URL(path, base), {
    method: "POST", headers, body: JSON.stringify(data), credentials: "omit", redirect: "error"
  });
  const result = await response.json();
  if (response.status === 401 && ownerSession && session === ownerSession) {
    session = ownerName = "";
    await render();
    status("登录已失效，请重新登录。");
  }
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
  if (registering !== create) {
    $("auth").reset();
    status();
  }
  registering = create;
  const consent = Boolean(authorization(location.hash));
  $("authTitle").textContent = consent ? "授权我的助手" : create ? "创建我的账号" : "登录我的账户";
  document.title = $("authTitle").textContent + " · 同频协作";
  $("username").autocomplete = create ? "off" : "username";
  $("displayLabel").hidden = !create;
  $("display").required = create;
  $("forgot").hidden = create;
  $("password").autocomplete = create ? "new-password" : "current-password";
  $("submitAuth").textContent = create ? "创建并继续" : "登录并继续";
  $("registerTab").setAttribute("aria-pressed", String(create));
  $("loginTab").setAttribute("aria-pressed", String(!create));
}
$("registerTab").onclick = () => tab(true);
$("loginTab").onclick = () => tab(false);
$("forgot").onclick = () => {
  loginReturn = authorization(location.hash) ? location.hash : "#account";
};

function promptAddress(label, address) {
  const url = new URL(address);
  const line = el("span", "\n", "prompt-source");
  line.append(el("span", label + " ", "source-label"));
  const value = el("span", "", "source-address");
  const parts = [url.origin + "/", ...(url.pathname.slice(1).match(/[^/]+\/?/g) || [])];
  if (url.hash) {
    const code = url.hash.slice("#invite=".length);
    parts.push("#invite=" + code.slice(0, 21), code.slice(21));
  }
  for (const part of parts) value.append(el("span", part, "address-part"));
  line.append(value);
  return line;
}
function landing({invitation, invalid, badConsent}) {
  publicHash = invitation ? new URL(invitation).hash : "#home";
  $("copyPrompt").hidden = $("promptBox").hidden = Boolean(invalid);
  if (invalid) {
    $("landingTitle").textContent = badConsent ? "授权地址无效" : "邀请链接无效";
    $("landingIntro").textContent = badConsent ? "请回到原助手重新发起授权。" : "请重新复制发邀助手给出的完整邀请链接。";
    $("promptText").replaceChildren();
    return;
  }
  $("landingTitle").textContent = invitation ? "用我的助手查看邀请" : "通用 Agent 协作网络";
  $("landingIntro").textContent = invitation
    ? "把邀请交给你的助手。它会告诉你是谁发来的，由你确认是否连接。"
    : "复制这句话，发给你常用的助手。接下来在原来的对话里继续。";
  $("promptText").replaceChildren(`请按 ${new URL("start", base).href} 帮我接入同频协作。`);
  if (invitation) $("promptText").append(promptAddress("邀请链接", invitation));
}
action("copyPrompt", button => copy(button, $("promptText").textContent, "指令已复制，请粘贴到自己的助手。"));
$("nextStepChoices").addEventListener("click", event => {
  const button = event.target.closest("button[data-prompt]");
  if (button) copy(button, button.dataset.prompt, "已复制，回到原助手粘贴即可。");
});
action("copyConsent", button => {
  if (!authorization(location.hash)) return;
  return copy(button, base.href + location.hash, "已复制。请到已登录页的「继续助手授权」中粘贴。");
});
action("resumeForm", () => {
  const value = $("consentAddress").value.trim();
  const url = URL.canParse(value) ? new URL(value) : null;
  if (!url || url.href !== base.href + url.hash || !authorization(url.hash)) {
    throw Error("请粘贴本服务的完整助手授权地址。");
  }
  $("consentAddress").value = "";
  location.hash = url.hash;
});

action("auth", async () => {
  const start = revision;
  const data = {username: $("username").value.trim(), password: $("password").value};
  if (registering) data.name = $("display").value.trim();
  const user = await api(registering ? "account/register" : "account/login", data);
  if (start !== revision) return;
  session = user.session;
  ownerName = user.name;
  tab(false);
  $("auth").reset();
  await render();
});
action("logout", async () => {
  await api("account/logout");
  session = "";
  location.replace(base.href);
});
function clearRecovery() {
  $("issueForm").reset();
  $("recoverForm").reset();
  $("issuedCode").value = "";
  $("issuedRecovery").hidden = true;
  $("issueForm").hidden = false;
}
action("issueForm", async () => {
  const start = revision;
  const response = api("account/recovery_issue", {password: $("issuePassword").value});
  $("issuePassword").value = "";
  const result = await response;
  if (start !== revision) return;
  if (typeof result.recovery_code !== "string" || !result.recovery_code) throw Error("未收到恢复码，请重新生成。");
  $("issuedCode").value = result.recovery_code;
  $("issueForm").hidden = true;
  $("issuedRecovery").hidden = false;
  $("copyRecovery").focus();
});
action("copyRecovery", button => copy(button, $("issuedCode").value, "已复制，请保存到密码管理器。"));
action("recoverForm", button => {
  confirmDanger(button, "确认重置密码？", "所有旧会话都会退出，助手授权将被收回。尚未接受的邀请会取消，本次恢复码也会失效。", "确认重置", async () => {
    const start = revision;
    const result = await api("account/recover", {
      username: $("recoverName").value.trim(), recovery_code: $("recoverCode").value.trim(), new_password: $("recoverPassword").value
    });
    if (start !== revision) return;
    if (result.ok !== true) throw Error("重置未完成，请重试。");
    tab(false);
    $("username").value = $("recoverName").value.trim();
    clearRecovery();
    passwordReset = true;
    return loginReturn;
  });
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
  return person.state === "ready" && person.can_send === false && person.can_receive === false ? "不可收发" : "";
}
function iconFace(preset) {
  const name = Object.hasOwn(presets, preset) ? preset : "robot";
  const tile = el("span", "", "icon-tile icon-" + name);
  tile.setAttribute("aria-hidden", "true");
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  svg.setAttribute("viewBox", "0 0 24 24");
  use.setAttribute("href", "#preset-" + name);
  svg.append(use);
  tile.append(svg);
  return tile;
}
function agentPath(id) {
  return "#agent/" + encodeURIComponent(id);
}
function scopesOf(agent) {
  return Array.isArray(agent.scopes) ? agent.scopes : (agent.scopes || "").split(/\s+/);
}
// Owner contacts contain one row per link. Reverse a same-owner link when viewing its receiving end.
function connectionFrom(row, agentId) {
  if (row.local_agent_id === agentId) return row;
  if (row.same_owner && row.peer_agent_id === agentId) {
    return {...row, local_agent: row.peer_agent, peer_agent: row.local_agent,
      can_send: row.can_receive, can_receive: row.can_send};
  }
  return null;
}
function usage(agent) {
  return agent.first_seen ? "已使用" : "待首次使用";
}
function drawWorkspace({agents, connections}, id) {
  selected = id ? agents.find(agent => encodeURIComponent(agent.id) === id) : agents[0];
  $("agentCount").textContent = agents.length;
  const list = $("agentList");
  const picker = $("mobileAgent");
  list.replaceChildren();
  picker.replaceChildren();
  for (const agent of agents) {
    const active = agent === selected;
    const link = document.createElement("a");
    link.href = agentPath(agent.id);
    link.className = "agent-option";
    if (active) link.setAttribute("aria-current", "page");
    const words = el("span", "", "option-text");
    const namesakes = agents.filter(other => other.name === agent.name);
    const state = usage(agent);
    const label = namesakes.some(other => other.id !== agent.id && usage(other) === state)
      ? state + " · " + agent.id.slice(-8) : state;
    words.append(el("strong", agent.name), el("small", label));
    link.append(iconFace(agent.icon), words);
    list.append(link);
    picker.add(new Option(namesakes.length > 1 ? agent.name + " · " + label : agent.name, agent.id, false, active));
  }
  if (!selected && agents.length) picker.selectedIndex = -1;
  picker.disabled = !agents.length;
  $("agent").hidden = !selected;
  $("agentPlaceholder").hidden = Boolean(selected);
  if (!selected) {
    $("agentPlaceholder").textContent = agents.length ? "找不到这位已授权的助手，请选择其他助手。" : "还没有已授权的助手。";
    return;
  }
  $("agentName").textContent = selected.name;
  $("agentUse").textContent = usage(selected);
  $("editIcon").replaceChildren(iconFace(selected.icon));
  const granted = scopesOf(selected);
  $("newConnection").hidden = !(granted.includes("pair") && granted.includes("read"));
  const rows = connections.map(row => connectionFrom(row, selected.id)).filter(Boolean);
  $("connectionCount").textContent = rows.length;
  const links = rows.map(row => {
    const peer = row.peer_agent || "对方助手待绑定";
    const owner = row.same_owner ? "我的助手" : row.peer_name || "对方账号";
    const alias = row.alias && row.alias !== peer && row.alias !== owner && !row.same_owner ? " · " + row.alias : "";
    const detail = [owner + alias, permissionText(row)].filter(Boolean).join(" · ");
    const link = item("contact", row.id, peer, detail, states[row.state] || "状态待核对", row.state !== "ready");
    link.href += "/" + encodeURIComponent(selected.id);
    return link;
  });
  $("agentConnections").replaceChildren(...(links.length ? links : [el("p", "这位助手还没有连接。", "empty")]));
  facts("agentFacts", [["授权权限", granted.map(scope => rights[scope] || scope).join("、")],
    ["首次使用", selected.first_seen ? dateText(selected.first_seen) : "尚未使用"], ["授权到期", dateText(selected.expires)]]);
  $("revoke").hidden = false;
}
async function loadWorkspace(id, start) {
  $("agent").hidden = true;
  $("agentPlaceholder").hidden = false;
  $("agentPlaceholder").textContent = "正在读取助手…";
  $("mobileAgent").disabled = true;
  const data = await api("account/agents", {include_connections: true});
  if (start !== revision) return;
  drawWorkspace(data, id);
}
$("mobileAgent").onchange = event => { location.hash = agentPath(event.target.value); };
for (const [name, labelText] of Object.entries(presets)) {
  const label = document.createElement("label");
  const input = document.createElement("input");
  input.type = "radio";
  input.name = "icon";
  input.value = name;
  label.append(input, iconFace(name), el("span", labelText));
  $("iconChoices").append(label);
}
$("editIcon").onclick = event => {
  $("iconError").textContent = "";
  const icon = Object.hasOwn(presets, selected.icon) ? selected.icon : "robot";
  $("iconForm").elements.icon.value = icon;
  openDialog($("iconDialog"), event.currentTarget);
  $("iconChoices").querySelector(":checked").focus();
};
$("cancelIcon").onclick = () => $("iconDialog").close();
action("iconForm", async () => {
  const start = revision;
  const agent = selected;
  const icon = $("iconForm").elements.icon.value;
  try {
    const result = await api("account/set_agent_icon", {id: agent.id, icon});
    if (start !== revision) return;
    agent.icon = result.icon;
    $("editIcon").replaceChildren(iconFace(result.icon));
    $("agentList").querySelector("[aria-current] .icon-tile")?.replaceWith(iconFace(result.icon));
    $("iconDialog").close();
    status("助手图标已保存。");
  } catch (error) {
    if (start === revision) $("iconError").textContent = error.message;
  }
});
$("newConnection").onclick = event => {
  $("connectionIntro").textContent = "复制指令，发给「" + selected.name + "」。";
  const choices = [...$("nextStepChoices").querySelectorAll("button[data-prompt]")].map(source => {
    const button = el("button", source.textContent, "connection-choice");
    button.onclick = () => {
      $("connectionDialog").close();
      copy($("newConnection"), source.dataset.prompt, "指令已复制，请发给「" + selected.name + "」。");
    };
    return button;
  });
  $("connectionChoices").replaceChildren(...choices);
  openDialog($("connectionDialog"), event.currentTarget);
};
$("closeConnection").onclick = () => $("connectionDialog").close();

async function loadContacts(next, start) {
  const detail = next.view === "contact";
  contactReturn = "#contacts";
  if (detail) {
    $("contactName").textContent = "连接详情";
    $("contactFacts").replaceChildren();
    $("disconnect").hidden = $("binding").hidden = true;
  } else $("contactList").replaceChildren(el("p", "正在加载…", "empty"));
  const scoped = detail && next.agentId;
  const data = scoped ? await api("account/agents", {include_connections: true}) : await api("owner/contacts");
  if (start !== revision) return;
  const rows = data.connections;
  if (!detail) {
    const links = rows.map(row => item("contact", row.id, row.alias, row.same_owner
      ? "我的助手 · " + row.local_agent + " ↔ " + row.peer_agent : permissionText(row),
      states[row.state] || "状态待核对", row.state !== "ready"));
    $("contactList").replaceChildren(...(links.length ? links : [el("p", "还没有连接。配对后可以在这里查看双方助手。", "empty")]));
    return;
  }
  const row = rows.find(person => encodeURIComponent(person.id) === next.id);
  if (!row) throw Error("找不到这条连接。");
  const agent = scoped && data.agents.find(person => encodeURIComponent(person.id) === next.agentId);
  selected = scoped ? agent && connectionFrom(row, agent.id) : row;
  if (!selected) throw Error("找不到这位助手的连接。");
  if (agent) {
    contactReturn = agentPath(agent.id);
    $("back").href = contactReturn;
    $("backLabel").textContent = agent.name;
  }
  const needsMine = selected.state === "needs_binding" && !selected.local_agent;
  const agents = needsMine ? (data.agents || (await api("account/agents")).agents) : [];
  if (start !== revision) return;
  drawContact(agent, agents);
}

function drawContact(agent, agents = []) {
  $("contactName").textContent = agent ? selected.peer_agent || selected.alias : selected.alias;
  const capability = value => value === true ? "可以" : value === false ? "不可" : "待核对";
  const local = selected.same_owner && !agent ? "发邀助手" : "我的助手";
  const peer = selected.same_owner && !agent ? "收邀助手" : "对端助手";
  facts("contactFacts", [["连接状态", states[selected.state] || "待核对"],
    [local, selected.local_agent || "尚未绑定"], [peer, selected.peer_agent || "尚未绑定"],
    ["对端账号", selected.same_owner ? ownerName + "（本人）" : selected.peer_name || "待核对"],
    [local + "发送", capability(selected.can_send)], [local + "接收", capability(selected.can_receive)]]);
  $("contactFacts").querySelector("dd").tabIndex = -1;
  const pending = selected.state === "needs_binding";
  const needsMine = pending && !selected.local_agent;
  $("binding").hidden = !pending;
  $("bindingTitle").textContent = needsMine ? "绑定我的助手" : "已绑定，等待对方选择助手";
  const eligible = agents.filter(person => {
    const scopes = scopesOf(person);
    return scopes.includes("pair") && scopes.includes("read");
  });
  const picker = $("bindAgent");
  picker.replaceChildren(new Option("请选择助手", "", true, true));
  picker.options[0].disabled = true;
  for (const person of eligible) {
    const duplicate = eligible.some(other => other.id !== person.id && other.name === person.name);
    const label = duplicate ? person.name + " · " + person.id.slice(-8) : person.name;
    picker.add(new Option(label, person.id));
  }
  $("bindForm").hidden = !needsMine || !eligible.length;
  $("bindEmpty").hidden = $("bindAccess").hidden = !needsMine || Boolean(eligible.length);
  $("bindSubmit").disabled = true;
  $("disconnect").hidden = false;
}
$("bindAgent").onchange = event => { $("bindSubmit").disabled = !event.target.value; };
action("bindForm", async () => {
  const start = revision;
  const picker = $("bindAgent");
  picker.disabled = true;
  try {
    const result = await api("account/bind_connection", {connection_id: selected.id, agent_id: picker.value});
    if (start !== revision) return;
    selected = {...selected, ...result};
    drawContact(null);
    if (selected.state === "needs_binding") $("bindingTitle").focus();
    else $("contactFacts").querySelector("dd")?.focus();
  } finally {
    picker.disabled = false;
  }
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
    if (!destination) return;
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
  confirmDanger(event.currentTarget, "收回「" + name + "」的授权？", "这位助手将失去账户访问权限，使用它的连接会暂停。", "确认收回", async () => {
    await api("account/revoke_key", {id});
    return "#agents";
  });
};
$("disconnect").onclick = event => {
  const {id} = selected;
  const name = $("contactName").textContent;
  const destination = contactReturn;
  confirmDanger(event.currentTarget, "断开与「" + name + "」的联系？", "双方将无法再通过这条连接传递消息。重新联系需要重新邀请。", "确认断开", async () => {
    await api("owner/disconnect", {connection_id: id});
    return destination;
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
  $("consentOwner").textContent = "当前账号 · " + ownerName;
  const oauth = Boolean(next.oauth);
  const info = await api(oauth ? "account/oauth_info" : "account/device_info", oauth ? {request: next.oauth} : {code: next.device});
  if (start !== revision) return;
  requiresCode = !oauth && info.requires_code === true;
  $("verifyLabel").hidden = !requiresCode;
  $("verifyCode").required = requiresCode;
  $("verifyCode").disabled = !requiresCode;
  const supported = oauth || requiresCode;
  $("deviceText").textContent = oauth ? "「" + info.name + "」请求连接。授权后将自动返回 " + info.destination + "，继续原助手的操作。"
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
    if (allow) {
      history.replaceState({assistantApproved: true, canPair: data.scopes.includes("read") && data.scopes.includes("pair")}, "", "#connected");
      await render();
    }
    if (oauth) {
      // The service validated this callback. Complete the existing host flow immediately.
      location.assign(result.redirect);
    } else if (!allow) {
      history.replaceState(null, "", "#account");
      await render();
      status("已拒绝这次连接。");
    }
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
  page = !session && !["landing", "connected", "recover"].includes(next.view) ? "authPage" : next.view === "agent" ? "agents" : next.view;
  const switching = page === "agents" && previous === "agents";
  if (page === "agents" && !switching) {
    $("agentList").replaceChildren();
    $("mobileAgent").replaceChildren();
    $("agentCount").textContent = "";
  }
  selected = request = null;
  if (previous === "consent") $("verifyCode").value = "";
  if (previous === "authPage" && page !== previous) { $("auth").reset(); tab(false); }
  if (previous === "recover" || previous === "recoveryIssue") clearRecovery();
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
  if (page === "connected") $("nextStepChoices").hidden = history.state?.canPair !== true;
  let parent = parents[page] || [publicHash, publicHash === "#home" ? "返回首页" : "返回邀请"];
  if (page === "recover") parent = [loginReturn, "返回登录"];
  $("backBar").hidden = page === "landing" || page === "connected";
  $("back").href = parent[0].startsWith("#") ? parent[0] : "#" + parent[0];
  $("backLabel").textContent = parent[1];
  $("accountLink").hidden = page !== "landing";
  if (page === "authPage") {
    const consent = next.view === "consent";
    $("moveConsent").hidden = !consent;
    tab(registering);
    $("authIntro").textContent = consent ? "请本人在此页登录，或用已登录的标签页继续。" : "管理自己的助手和连接。";
    if (passwordReset) {
      status("密码已重置。请用新密码登录，再保存新的恢复码。");
      passwordReset = false;
    }
  }
  if (page === "account") $("accountName").textContent = ownerName;
  const heading = $(page).querySelector("h1");
  if (previous && !switching) { heading.focus({preventScroll: true}); window.scrollTo(0, 0); }
  document.title = heading.textContent + " · 同频协作";
  try {
    if (page === "agents") {
      await loadWorkspace(next.id, start);
      if (start !== revision) return;
      if (switching && next.id) {
        const active = matchMedia("(max-width: 700px)").matches ? $("mobileAgent") : $("agentList").querySelector("[aria-current]");
        active?.focus({preventScroll: true});
      }
    } else if (page === "contacts" || page === "contact") await loadContacts(next, start);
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
    if (page === "agents") {
      selected = null;
      $("agent").hidden = $("agentPlaceholder").hidden = true;
      $("agentList").replaceChildren();
      $("mobileAgent").replaceChildren();
      $("mobileAgent").disabled = true;
      $("agentCount").textContent = "";
    }
    if (page === "contacts") $("contactList").replaceChildren();
    status(error.message, true);
    $("retry").hidden = false;
  }
}
$("retry").onclick = render;
window.addEventListener("hashchange", render);
window.addEventListener("pagehide", () => {
  clearRecovery();
  $("manualText").value = "";
  $("password").value = $("verifyCode").value = $("secret").value = "";
});
render();
