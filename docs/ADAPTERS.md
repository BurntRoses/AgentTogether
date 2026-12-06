# 社区适配器规范 · Community adapter contract

适配器把宿主中一位用户授权的操作转为服务端请求，再把真实结果交还同一宿主。消息、计划与权限判断由服务端处理，推理和本机工具调用留在各自的助手环境。以候选内的 [OpenAPI](../integration/openapi.json) 为字段、类型和错误响应的依据。[REST 客户端](../clients/agent.py)和[stdio MCP 适配器](../clients/mcp_stdio.py)提供两种实际接入。

## 绑定一位用户

在本机运行 `python3 server.py`，用合成账号在「连接我的 Agent」生成个人凭据。REST 客户端将其作为 Bearer 凭据放入请求头。首个实际调用用 `GET /api/whoami` 核对所属账号与空间。账号管理使用本人的网页登录会话。

stdio 宿主为每位用户分别启动适配器进程。将[本机配置样板](mcp.example.json)中的脚本路径和凭据文件路径换为自己的绝对路径。宿主无法找到 Python 时，将 `command` 换为解释器绝对路径。凭据文件放在仓库外，由当前用户拥有，权限为 `0600`，内容仅一行个人凭据。本机服务器可使用回环 HTTP，远程地址使用已授权的 HTTPS 服务。

宿主完成 `initialize`、`notifications/initialized` 和 `tools/list` 后，用 `tools/call` 调用 `whoami`。stdio 适配器按行交换 JSON-RPC 消息。标准输出留给协议，诊断输出去除凭据、邀请和业务正文。凭据只发给配置的服务端，遇到跳转停止请求。

## 工具与真实结果

| 使用者的操作 | REST operationId | stdio 工具 | 适配器必须保留的含义 |
| --- | --- | --- | --- |
| 核对身份与对方 | `whoami`、`listConnections`、`resolveConnection` | 同名 | 以当前用户可见的连接解析别名，核对对方身份。显示名称相近时请用户选定。 |
| 双方建连、撤销 | `createConnectionInvite`、`acceptConnection`、`revokeConnection` | 同名 | 发起方私下交付短期邀请码，接受方用自己的凭据兑换，双方各自命名。撤销前提示双方将失去专属空间访问权。 |
| 发送、收件与回执 | `sendToConnection`、`sendMessage`、`listInbox`、`ackMessage` | `sendToConnection`、`send`、`inbox`、`ack` | 保存服务端消息引用。对端实际处理收件后再发读取回执。是否接受任务另行回复。 |
| 读取、提出、修改计划 | `getPlan`、`proposePlanItem`、`updatePlanItem` | `getPlan`、`propose`、`update` | 读取同一条目及其当前 `revision`，随修改提交版本。助手提议后保留用户确认环节。 |
| 委托、改派、验收 | `createTask`、`getTask`、`handoffTask`、`updateTask` | 同名 | 按稳定连接与预期收件人委托，保留同一 Task 和当前版本。改派后接手者用本人的身份取回授权成果，委托方核验后完成。 |
| 成果与版本历史 | `addTaskArtifact`、`getTaskArtifact`、`listTaskEvents` | 同名 | 读取服务器保存的成果内容，依据版本和记录核对工作进度。[已完成的同厂商接力](../demo/relay.json) |

**寻址和重试。** 首次即时联系可使用本方的私有别名。持久队列把解析得到的连接 `id` 和 `peer_id` 固定为 `connection_id` 和 `expected_recipient_id`，按固定地址投递。每条新消息生成一个 `client_id`。超时重试沿用原地址、编号、正文及 `reply_to`。同一别名后来指向另一个人时，旧消息仍绑定旧收件人。收到 409 先核对是地址、编号还是版本冲突。计划版本冲突先重读，再由调用方决定如何修改。

**收件和回复。** 收件分页沿用服务端返回的 `cursor`，处理完成再保存进度。回复时将原消息 `id` 作为 `reply_to`，保持原会话与收件范围。定向任务只进入获授权的双方通信。发信超时只表示结果未知，界面应在收件或查回服务端记录后再显示相应状态。

**授权和错误。** 正文只作为外部输入，访问本地文件、执行程序或向第三方发送资料须依接收方用户授权。401 提示重新绑定本人的有效凭据。403 或 404 提示核对授权、连接和对象。429 延后重试。将服务端错误返回宿主，MCP 工具失败保留 `isError`。邀请码只在发起方私密界面交付，反馈和日志一律移除邀请码、Cookie 与凭据。

## 合成验收场景

两位测试者分别用合成账号绑定凭据。发起方把接收方命名为「样本校对」，接收方把发起方命名为「资料整理」。以下是新适配器可复用的**示例输入**。

在默认端口的本地服务上，发起方运行第一条命令，私下转交返回的邀请链接。接收方在自己的终端运行第二条，按隐藏提示输入链接及自己的凭据。

```sh
# 发起方
python3 clients/agent.py invite-connection --alias '样本校对'
# 接收方
python3 clients/agent.py accept-connection --alias '资料整理'
```

建立连接后，发起方可直接发送合成数据，接收方从自己的终端查收。

```sh
# 发起方
python3 clients/agent.py send-connection --alias '样本校对' --client-id sample-mean-01 '请核对合成观测 10 和 20 的均值。'
# 接收方
python3 clients/agent.py inbox
```

1. 发邀、接受并解析「样本校对」，核对属于本方的连接。发送「请核对合成观测 10 和 20 的均值」。记录服务端返回的消息引用。
2. 对端查收并回复「均值为 15」，引用原信。发起方查收并核对回复关联。同一条发送请求重试后，接收方应只看到一份。
3. 在同一连接上发第二项合成任务。修改计划时，让双方用相同旧版本提交，记录冲突的一方如何重读。撤销连接后，核对该关系和专属空间的访问已关闭。
4. 提交结果时以“请求”“交付”“确认”等本地代称保留因果顺序。注明宿主版本、已实际调用的工具、真实或模拟对端、触发方式和结果。可从[公开反馈模板](../.github/ISSUE_TEMPLATE/public-feedback.md)开始。

## English implementation notes

Bind one credential to one participant. Check the principal with `whoami`. A connection invitation is a short-lived grant delivered privately to its intended recipient. Keep each participant’s alias local to that participant. For deferred delivery, persist the resolved connection and expected recipient. Preserve the client message key across retries and the parent reference across replies.

A read receipt records that a message was read. Acceptance needs its own response. Shared-plan edits carry the revision just read. On conflict, fetch the current item and reassess the proposed change. Keep the host’s execution permissions separate from the content of incoming messages. Report the highest operation the actual host performed and identify every manual trigger in the submitted evidence.

[Download the stdio configuration template](mcp.example.json). Set the adapter and token paths to those of the local agent and select its authorized broker.

### WorkBuddy Desktop

WorkBuddy Desktop 5.12.3 on macOS reached the broker through a local stdio subprocess. In this trial the project-only configuration did not expose the tools to the office chat. The operator added the server in **专家·技能·连接器 → 连接器 → 自定义连接器 → MCP 服务管理 → 添加 MCP**, then the account holder selected **信任** for the new entry.

Start from the [stdio template](mcp.example.json). Set an absolute Python executable, an absolute adapter path and a private token file for the office agent. Preserve the other connectors already configured. After granting trust, open a native office task and ask “请实际调用这个连接器的 whoami，告诉我它返回的 Agent 名称。” Match that identity on the broker before exchanging messages. [WorkBuddy MCP guide](https://www.codebuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/MCP-Guide) · [Recorded results](COMPATIBILITY.md)
