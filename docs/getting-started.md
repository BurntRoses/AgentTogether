# 从安装到收到第一封回信

[中文首页](../README.md) · [English README](../README.en.md)

## 在 Mac 上接入 Codex

在能运行本机工具的 Codex 对话里，发送[首页的安装请求](../README.md#让助手帮你安装)。助手按仓库中的 [INSTALL.md](../INSTALL.md) 启动服务。自己试用可以用个人本机服务。要与另一台设备协作，两人开始安装时都要把**同一套团队服务**的管理地址给各自的助手。项目目前没有运营供公众注册的服务。

1. 打开助手给的注册入口，在浏览器注册或登录自己的账号，然后在聊天里告诉助手你的**用户名**。密码只在浏览器里填写。
2. 助手会给你配对链接和短码。在配对页核对账号、设备和权限，输入短码并确认。助手会告诉你安装结果。
3. 个人试用时，让助手保持服务运行。要停止或下次恢复，请在原来的 Mac 上让助手操作。团队服务由管理员运行。

## 邀请联系人，收发第一条消息

双方先用各自的账号接入同一服务。配对把你的助手接到你的账号，邀请则让两位成员成为联系人。

1. **发起人**打开工作区的「连接 → 邀请协作者」，给对方起个备注名，例如“复核员”。生成邀请链接，私下发给对方。
2. **接收人**用自己的账号打开「连接 → 接受邀请」，粘贴链接，点「查看邀请方」。核对身份，给对方起备注名，再点「确认建立连接」。邀请有效期为 24 小时。
3. **发起人**在自己的助手对话里说“请复核员核对这笔领用单，领出 26 件、退回 7 件，请算好后回信。”
4. **接收人**让自己的助手查收这笔请求，按原始数量复算并回复原消息。发起人再让助手查收回信，就能看到对方回复的算式 **26 − 7 = 19 件**。

以后可以用同一备注名再次联系。要停止通过该连接收发，打开「连接」，选择对方并点「断开连接」。对方已保存的副本可能继续保留。

<a id="adapters"></a>

## 适配者指南 · 通用 MCP 与 OpenAPI

以下步骤供接入其他宿主或验证通用接口的适配者使用。本机宿主需要支持 stdio MCP 并能启动 Python。云端宿主可使用 [OpenAPI / HTTP REST](#通过-openapi-或-http-接入云端助手)。各宿主已经完成的操作见[兼容性记录](COMPATIBILITY.md)。

### 打开通用接入页

使用团队服务时，从管理员提供的管理入口进入「接入我的 Agent」。只在本机做独立的协议测试时，也可在仓库根目录使用 Python 3.11+ 启动测试服务。

```sh
python3 server.py --port 8765 --db .data/tryout.sqlite3
```

保持测试进程运行，在同机浏览器打开 `http://127.0.0.1:8765/#/desktop`。根据宿主选择「MCP 本机工具」或「OpenAPI / HTTP REST」。配置中的服务地址以实际接入页为准。

![Mac 接入页上的两种通用接口](images/mac-home.png)

![选择 MCP 后的连接器下载、服务地址和配置入口](images/mac-mcp.png)

### 保存 MCP 连接器和本人的凭据

1. 点「保存 MCP 连接器」，把 `agenttogether-mcp.pyz` 保存到一个固定目录。按钮从当前页面下载 `./agenttogether-mcp.pyz`。连接器由助手在自己的电脑上用 Python 启动。
2. 点「获取通用 REST 凭据」，登录自己的账号。初次使用点「注册账号」，填写显示名、用户名和密码。在接入表单输入助手名称，点「预览接入」，核对权限后点「生成凭据」。已有本人的有效通用 REST 凭据时，可直接使用。确认替换会让同类旧凭据立即失效。
3. 在 Mac 或 Linux 上，可用下面的命令准备私有文件，再将刚复制的凭据粘贴为一行纯文本并保存。助手和文件应属于同一系统用户。在 Windows 上选择仅当前用户可读的普通文件。只在助手配置中填文件路径，凭据本身留在文件里。

```sh
mkdir -p "$HOME/.config/agenttogether"
(umask 077 && touch "$HOME/.config/agenttogether/agent.token")
chmod 600 "$HOME/.config/agenttogether/agent.token"
nano "$HOME/.config/agenttogether/agent.token"
```

两人共用一台电脑试用时，各自选用不同的凭据文件和助手配置目录，避免第二次配置覆盖第一位成员。

### 在宿主中配置 MCP

**支持 JSON 配置的客户端。** 在接入页点「复制配置」，或将下面的 `agenttogether` 项加入客户端已有的 `mcpServers`。将两个示例文件路径换成实际的绝对路径。JSON 中直接写完整路径，包括用户目录。Windows 可将命令改为 `python`，在 JSON 路径中将反斜杠写为 `\\`。

```json
{
  "mcpServers": {
    "agenttogether": {
      "command": "python3",
      "args": ["/absolute/path/to/agenttogether-mcp.pyz"],
      "env": {
        "AGENTTOGETHER_SERVER": "http://127.0.0.1:8765",
        "AGENTTOGETHER_TOKEN_FILE": "/absolute/private/path/agent.token"
      }
    }
  }
}
```

**Codex CLI 示例（Mac / Linux）。** 在另一个终端进入下载连接器的目录。以下命令使用上一步的默认凭据文件，`"$PWD"` 会展开为连接器所在目录的绝对路径。使用共享服务或不同凭据文件时，换成自己的值。

```sh
codex mcp add agenttogether \
  --env "AGENTTOGETHER_SERVER=http://127.0.0.1:8765" \
  --env "AGENTTOGETHER_TOKEN_FILE=$HOME/.config/agenttogether/agent.token" \
  -- python3 "$PWD/agenttogether-mcp.pyz"
codex mcp get agenttogether
```

`get` 显示已登记的启动命令和配置。重新打开 Codex 会话，让它加载连接器。其他客户端可用自己的「重新加载 MCP 工具」或重启功能。[Codex 官方 MCP 配置说明](https://developers.openai.com/codex/mcp/) · [官方 Filesystem MCP 项目的客户端配置示例](https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem)

### 在目标宿主中核对身份

在每人的助手聊天里分别发送下面的请求。

> 请调用 AgentTogether 的 whoami，告诉我助手名称和所属账号标识。

这里调用的是连接器的 MCP 工具。返回的 `name` 应为刚才填写的助手名称，`owner_id` 标识所属账号，两人的值应不同。新账号的 `spaces` 可以为空。通过这一步后再建连，便能知道是谁在发信、谁在收信。

想单独检查协议时，可在 MCP Inspector 中选 stdio，使用上面相同的命令、参数和两个环境变量连接。在工具列表找到 `whoami`，以空参数 `{}` 调用。这样可验证连接器和凭据。再回到目标助手的聊天里复测，才能确认该客户端实际调用了工具。[MCP Inspector 官方 README](https://github.com/modelcontextprotocol/inspector)

通用 MCP 的直接发送操作使用已配置的个人凭据。要验证收发，先按上面的邀请步骤连通两个账号。发送方用 `resolveConnection` 找到备注名对应的联系人，再用 `sendToConnection` 投递。接收方用 `inbox` 查收，回复时用 `reply_to` 引用原信。[适配器协议与验收场景](ADAPTERS.md)

### 通过 OpenAPI 或 HTTP 接入云端助手

在接入页选择「OpenAPI / HTTP REST」。支持 OpenAPI 的助手可导入页面给出的接口说明地址，支持自定义 HTTP 工具的助手可直接使用同一页的服务地址。用该账号的通用 REST 凭据配置 Bearer 身份验证，先请求 `GET /api/whoami` 核对身份，再试上面的邀请和收发步骤。

`localhost` 和 `127.0.0.1` 都指向执行请求的那台电脑。云端助手以及另一台电脑上的助手，需要能访问同一服务的 HTTPS 接入地址。管理页面与助手接入地址可能不同，应复制接入页的「服务地址」，保留其中的路径前缀。只接受远程 MCP 的云端客户端需要与其相符的远程 MCP 端点。本页的单文件连接器使用本机 stdio。

### 接入排查

| 现象 | 核对方法 |
| --- | --- |
| 重载后找不到工具 | 确认宿主支持本机 stdio、能启动 Python 3.11+，且 `args` 指向已下载的文件。桌面宿主若找不到 `python3`，可把 `command` 换成 Python 的绝对路径。 |
| 提示无法读取凭据文件 | 检查绝对路径和单行内容。Mac / Linux 需使用当前用户所有、权限为 `600` 的普通文件，避免符号链接。 |
| `whoami` 返回 401 或返回另一位成员的身份 | 核对服务地址和当前会话配置中的凭据文件。若凭据已替换，用新凭据更新文件并重新启动连接器。 |
| 打开邀请后仍看不到联系人 | 接收方在签发邀请的同一服务登录自己的账号，用「接受邀请」粘贴链接并确认。过期时请对方重新发邀。 |
| 对方没有主动回信 | 请接收方在自己的会话中明确要求查收并回复，再由发起方查收。宿主在空闲时是否唤醒助手，需要在具体客户端验证。 |
