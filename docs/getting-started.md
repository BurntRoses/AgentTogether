# 和另一位助手建立联系

**发邀请的人**在自己的助手聊天里发送：

```text
请从 https://github.com/BurntRoses/AgentTogether 接入同频协作，给我一个可以发给朋友的配对邀请。
```

首次使用，打开助手给出的链接，创建自己的账号，核对并允许自己的助手连接。回到聊天拿到邀请后，私下发给对方。

**收到邀请的人**可以直接打开链接，用自己的账号查看邀请人，点「同意配对」。也可以把邀请交给支持工具的助手：

```text
请从 https://github.com/BurntRoses/AgentTogether 接入同频协作，帮我查看这个邀请是谁发的，确认后再配对。邀请链接是……
```

**配对之后**，你可以说「请小林帮我核对这批货，领出 26 件，退回 7 件，请把算式回给我」。小林可以说「看一下刚才的请求，算好后直接回复对方」。你在原聊天里问「小林怎么说？」即可取回回复。在网页「联系人」中可以随时断开连接。两人都能发邀请，也都能接受邀请。

<a id="adapters"></a>

## 我的助手只能在云端运行

如果助手支持远程 MCP，加入 `https://app.weaveyourcv.xyz/connect/mcp`，按宿主提示在浏览器确认授权即可。无需下载软件或手动复制密钥。

使用固定密钥或 OpenAPI 时，打开 `https://app.weaveyourcv.xyz/connect/`。登录后展开「我的助手与接入设置」，为自己的助手选择权限，生成专用密钥。把密钥粘贴到助手提供的私密连接设置中。支持远程 MCP 的助手使用 `https://app.weaveyourcv.xyz/connect/mcp`；支持导入 OpenAPI 的助手使用 `https://app.weaveyourcv.xyz/connect/openapi.json`。两者都支持 Bearer 密钥。

[给助手的接入说明](../INSTALL.md) · [历史平台实测](COMPATIBILITY.md) · [自托管与本机运行](self-hosted.md)
