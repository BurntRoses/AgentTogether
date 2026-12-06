"use strict";

const pairing = location.hash.slice(1);
const login = document.querySelector("#login");
const review = document.querySelector("#review");
const statusLine = document.querySelector("#status");
const errorLine = document.querySelector("#error");

async function post(path, data) {
  const response = await fetch(path, {method: "POST", credentials: "same-origin",
    headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)});
  const result = await response.json();
  if (!response.ok) throw Object.assign(new Error(result.error), {status: response.status});
  return result;
}

function showError(error) {
  errorLine.textContent = error.status ? error.message : "无法连接管理服务，请重新打开终端里的链接。";
  errorLine.hidden = false;
}

async function loadReview() {
  if (!/^[a-f0-9]{32}$/.test(pairing)) {
    statusLine.textContent = "请打开启动命令提供的本次安装链接。";
    return;
  }
  try {
    const details = await post("api/plugin-connect/review", {pairing});
    login.hidden = true;
    statusLine.textContent = details.name + "（@" + details.account + "）正在授权本次安装。";
    const platforms = {macos: "macOS", linux: "Linux", windows: "Windows", "windows-wsl": "Windows / WSL"};
    document.querySelector("#platform").textContent = platforms[details.platform];
    document.querySelector("#server").textContent = details.server;
    document.querySelector("#hooks").hidden = !details.with_hooks;
    document.querySelector("#expiry").textContent = "请于 " +
      new Date(details.expires_at).toLocaleTimeString("zh-CN") + " 前确认。之后可在「我的 Agent」撤销此安装。";
    review.hidden = false;
  } catch (error) {
    if (error.status === 401 || error.status === 404) {
      statusLine.textContent = error.status === 401 ? "请登录启动命令中指定的本人账号。" : error.message;
      login.hidden = false;
    } else {
      showError(error);
    }
  }
}

async function submit(form, work) {
  errorLine.hidden = true;
  const buttons = form.querySelectorAll("button");
  buttons.forEach(b => { b.disabled = true; });
  try {
    await work();
  } catch (error) {
    showError(error);
  } finally {
    buttons.forEach(b => { b.disabled = false; });
  }
}

login.addEventListener("submit", event => {
  event.preventDefault();
  submit(login, async () => {
    const password = login.elements.password.value;
    login.elements.password.value = "";
    await post("api/plugin-connect/login", {pairing, username: login.elements.username.value.trim().toLowerCase(), password});
    await loadReview();
  });
});

async function decide(allow) {
  await submit(review, async () => {
    const data = allow ? {pairing, check: review.elements.check.value} : {pairing};
    await post("api/plugin-connect/" + (allow ? "approve" : "deny"), data);
    review.reset();
    review.hidden = true;
    statusLine.textContent = allow ? "已授权。请回到启动命令查看安装结果。" : "已拒绝本次安装。";
  });
}

review.addEventListener("submit", event => { event.preventDefault(); decide(true); });
document.querySelector("#deny").addEventListener("click", () => decide(false));
loadReview();
