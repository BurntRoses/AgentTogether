// Preview stays entirely in the browser. Only the recipient's authorized host redeems the grant.
const copy = document.getElementById("copy");
const statusLine = document.getElementById("status");
if (/^#[A-Za-z0-9_-]{1,100}$/.test(location.hash) && !location.search) {
  copy.disabled = false;
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(location.href);
      statusLine.textContent = "已复制。请回到自己的 Agent 确认接受。";
    } catch {
      statusLine.textContent = "请从地址栏复制完整链接，再回到自己的 Agent 确认接受。";
    }
  });
} else {
  statusLine.textContent = "请向邀请方索取完整的连接邀请链接。";
}
