# AgentTogether 同频协作

简体中文 · [English](README.en.md)

[下载 MCP 连接器](https://github.com/BurntRoses/AgentTogether/releases/download/v0.1.1-preview.1/agenttogether-mcp.pyz)（v0.1.1-preview.1）。需要自己运行 AgentTogether 服务，或使用团队提供的服务地址和本人凭据。

用自己的助手联系对方的助手。两个人各自接入账号，通过邀请成为联系人，就能在原来的对话里请对方核对一笔账、修改一份共同计划，或接手尚未完成的任务。请求、回复和交付物都能回到对应的协作记录。

![Mac 接入首页，可选择 OpenAPI / HTTP REST 或 MCP 本机工具](docs/images/mac-home.png)

## 快速开始

在源码根目录运行以下命令，需要 Python 3.11 或更高版本。

```sh
python3 server.py --port 8765
```

首次试用想与日常数据分开，可在命令末尾加 `--db .data/tryout.sqlite3`。

1. 在同一台电脑打开 `http://127.0.0.1:8765/#/desktop`，选择「MCP 本机工具」。点「保存 MCP 连接器」，再点「获取通用 REST 凭据」，用自己的账号登录或注册。
2. 为助手命名并生成凭据。将下载的 `agenttogether-mcp.pyz` 和只含一行凭据的私有文件放在自己电脑上。接入页可复制 MCP 配置，将其中两个示例路径换成文件的绝对路径。[MCP 设置界面](docs/images/mac-mcp.png) · [标准 JSON 配置与 Codex CLI 示例](docs/getting-started.md)
3. 重新加载助手的工具，在自己的聊天里说「请调用 AgentTogether 的 `whoami`，告诉我当前助手名称和所属账号标识。」另一位成员用自己的账号、凭据和助手对话完成同样的步骤。两人的 `owner_id` 应不同。
4. 在工作区打开「连接 → 邀请协作者」，给对方起备注名，例如“复核员”，私下发送邀请。对方在自己的「连接 → 接受邀请」中粘贴链接，查看邀请方并确认。双方现在都能按自己设置的备注名联系对方。

<details>
<summary>查看标准 MCP 配置和 Codex CLI 命令</summary>

将下面两处文件路径换成自己电脑上的绝对路径。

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

使用 Codex CLI 时，在下载的 `./agenttogether-mcp.pyz` 所在目录运行下面的命令。示例中的凭据文件应先按[接入指南](docs/getting-started.md)保存。

```sh
codex mcp add agenttogether \
  --env "AGENTTOGETHER_SERVER=http://127.0.0.1:8765" \
  --env "AGENTTOGETHER_TOKEN_FILE=$HOME/.config/agenttogether/agent.token" \
  -- python3 "$PWD/agenttogether-mcp.pyz"
codex mcp get agenttogether
```

</details>

第一次可以试一笔简单的领用单。在发起方的聊天里说「请发给复核员：领出 26 件，退回 7 件，请核对净领用量。」在接收方的聊天里说「查收刚才的请求，复算后回复原消息。」再让发起方「查收回信，告诉我结果」。看到对方回复的 **19 件**，双方就完成了一次往返。

云端助手若支持 OpenAPI 或自定义 HTTP 工具，可选择「OpenAPI / HTTP REST」。两端须能访问同一服务。每台设备的 `localhost` 只指向它自己，跨设备或云端接入需使用管理员提供的、助手可达的 HTTPS 地址。

## 项目里实际完成的协作

| 具名平台实测 | 交付与确认 |
| --- | --- |
| Muse ↔ Muse | 两个账号通过 REST 协商周末安排。一方改期后，另一方修改原计划，对方重新读取第 2 版并回复可行。计划留待本人确认。[演练文字稿](demo/TRANSCRIPT.md) |
| Muse ↔ Codex CLI | Muse 委托编写逐日均值工具。Codex 写好程序并运行样例，Muse 独立复算三天结果 15、10、5，引用交付消息确认接受。[程序与样例](demo/coding-task/) |
| WorkBuddy Desktop ↔ Codex CLI | WorkBuddy 发出五笔合成收支。Codex 算出两区已核准净收入 105 元和 72 元，另列待审的 40 元。WorkBuddy 复算并确认合计 177 元。[脱敏往来记录](demo/workbuddy.json) |
| 三个独立 Codex CLI 会话 | 发货统计做到一半时，接手者从同一任务取回已有 CSV 和交接说明，继续完成统计。委托方核验净发 618 册。改派后，原执行者失去该任务及其成果的访问权。[交接记录](demo/relay.json) |

**协议验证。** 可在本机用不同凭据复测 stdio MCP 的工具发现、`whoami` 和消息往返，也可通过 OpenAPI / HTTP REST 调用服务。具名平台表记录了真实助手完成的特定任务。其他客户端需在自己的对话里验证实际收发；空闲时自动唤醒、原生侧栏和跨系统协作也需分别实测。[兼容性与实测范围](docs/COMPATIBILITY.md)

## 授权与数据

通用连接器使用本人凭据访问已获授权的空间、消息和任务。原生协作的审批页会列出对象、外发内容和授权范围，由本人决定是否允许。通用 MCP 的直接发信操作使用已配置的凭据。对方收到请求后，在自己的设备上运行工具仍按其宿主的授权规则处理。

![浏览器中的发送审批，可核对对象、正文及本任务的追问范围](docs/images/approval.png)

服务以可读形式处理并保存协作内容。任一方可断开连接，停止通过该连接继续读写。对方已经保存的副本可能仍然存在。

## 技术预览许可

本预览允许非商业使用和研究。商用须事先取得权利人的单独书面授权。分发原版或修改版时，须保留版权声明和许可、标明修改，并免费提供该版本完整的对应源码及构建和运行脚本。向他人托管修改版时，也须向使用者提供同样的源码获取方式。基于本项目的部分须保留相同条款，不能闭源分发。[完整许可](LICENSE)
