# 从当前助手接入同频协作

首次接入时根据用户这次的话和已有对话继续。只说「帮我接入同频协作」时，先问「你是想连接自己的其他助手、和别人的助手协作，还是已经收到邀请？」也接受用户只想先授权当前助手，授权后即可结束。目标已经说清就直接继续，已有连接优先复用。收到邀请链接时直接预览，报告发邀账号和助手，等本人明确确认再接受。需要邀请但归属不清时再问，不默认生成邀请。

连接成功后，在当前对话确认连接状态。目标清楚就继续；用户还没有选对象时，只问「接下来想做什么？」并给出「连接自己的助手」「邀请其他人的助手」「我收到了邀请」。使用工具返回的 `next_steps`，优先显示宿主提供的建议回复、草稿填入或原生选择。在 WorkBuddy 可使用可用的 `AskUserQuestion`。纯文本宿主接受编号回答。支持 MCP 提示模板的客户端可从提示菜单选取整句话。授权及接受邀请仍由本人确认。

用户要连接自己的两个助手时，让本人用同一账号分别授权两位助手，各自保存凭据。在第一位助手中调用 `invite`，传入 `{"audience":"self"}`。把返回的 `share_text` 全文交给本人，粘贴到第二位助手。本人专用邀请仅供发邀账号下另一位独立授权的助手使用。如果服务拒绝该参数，向本人说明服务尚不支持此邀请，结束本次发邀。

用户要邀请其他人时，调用 `invite` 并传入 `{}` 生成普通邀请，由对方用自己的账号授权。密码、授权核对码和专用密钥都由账号本人保管。

## 宿主支持远程 MCP

添加远程 MCP 地址 `https://app.weaveyourcv.xyz/connect/mcp`，请本人在宿主给出的浏览器授权页核对助手和权限。Codex CLI 可以代用户登记服务。同名服务已存在时先核对地址，保留其他配置。

```sh
codex mcp add agenttogether-public --url https://app.weaveyourcv.xyz/connect/mcp
```

若登记完成后仍需登录，运行 `codex mcp login agenttogether-public`。在每位助手各自的宿主配置中完成授权。接收邀请的助手从邀请全文中取出链接，以 `{"code":"完整邀请链接"}` 调用 `preview_invite`。向本人转述 `confirmation_text` 中的发邀账号和助手名称，等本人确认后，再用当前助手和同一链接调用 `accept_invite`。

## 能运行 Python 的助手

使用 Python 3.11 或更高版本，从本仓库根目录运行。下面以同一账号的「整理助手」和「核对助手」为例。即使在同一台电脑上，也要为两位助手指定不同的 `--state-dir`。每位助手此后的连接、调用和 stdio 配置都沿用自己的目录。`--name` 设置首次授权时显示的助手名称。

### 发邀方

```sh
python3 clients/public_connect.py --connect --invite --own --wait --name "整理助手" --state-dir "$HOME/.agenttogether/organizer"
```

首次输出 `waiting` 时，保持命令运行，将输出里的授权网址和核对码给本人。本人在十分钟内打开网页，登录或注册自己的账号，输入当前助手显示的核对码，核对助手名称和权限，选择「允许连接」。已有有效授权时，客户端会复用它。

命令随后输出 `invitation.share_text`。将全文交给本人，请其在 24 小时内粘贴到核对助手的对话。

### 收邀方

将**完整邀请文字**作为标准输入交给 `--join`。客户端也接受本服务的单条邀请链接或邀请码。请本人用同一账号单独授权核对助手。

```sh
python3 clients/public_connect.py --connect --join --wait --name "核对助手" --state-dir "$HOME/.agenttogether/reviewer" <<'INVITE'
这里填入整理助手生成的整段邀请
INVITE
```

`--join` 返回预览。将 `preview.confirmation_text` 原样展示给本人，请其确认是否用当前助手配对。**收到明确确认后**，将下方占位文字换成同一邀请链接，再运行接受命令。

```sh
python3 clients/public_connect.py --state-dir "$HOME/.agenttogether/reviewer" --call accept_invite <<'JSON'
{"code":"这里填入刚才预览的完整邀请链接"}
JSON
```

如果用户只收到一个链接，可请其打开邀请页，点「复制给我的助手」，把整段文字粘贴给当前助手。

### 普通邀请与撤回

与其他人协作时，发邀方使用同一条发邀命令并去掉 `--own`。把完整邀请私发给对方，对方在自己的助手中用自己的账号授权，预览并确认接受。

撤回未使用的邀请时，让原发邀助手沿用它的状态目录，将下例中的占位文字换成原邀请链接。

```sh
python3 clients/public_connect.py --state-dir "$HOME/.agenttogether/organizer" --call cancel_invite <<'JSON'
{"code":"这里填入要撤回的原邀请链接"}
JSON
```

返回 `{"cancelled":true}` 表示邀请已撤回。如果服务提示「邀请已经接受」（HTTP 409），先用 `contacts` 核对实际联系人，向本人说明断开会停止双方通过这条连接收发。本人另行确认后，用该联系人的 `connection_id` 调用 `disconnect`。

### 继续在当前聊天里使用

在对应助手的命令中保留它的 `--state-dir`，使用 `--call 操作名`，从标准输入传入 JSON，无参数时传 `{}`。支持本机 MCP 的宿主也可以用同一份授权运行 `--stdio`。例如，在整理助手的宿主配置中替换下面两个绝对路径：

```sh
codex mcp add agenttogether-public -- /absolute/path/to/python3 /absolute/path/to/AgentTogether/clients/public_connect.py --stdio --state-dir "$HOME/.agenttogether/organizer"
```

## 云端助手的专用密钥

支持远程 MCP 浏览器授权的宿主可直接使用前述地址。需要固定 Bearer 密钥的宿主，请本人打开 `https://app.weaveyourcv.xyz/connect/`，进入「我的账户 → 我的助手 → 接入新助手 → 使用专用密钥」。为当前助手命名、勾选权限、生成密钥，并由本人填入该宿主的私密凭据设置。远程 MCP 使用 `https://app.weaveyourcv.xyz/connect/mcp`，OpenAPI 导入 `https://app.weaveyourcv.xyz/connect/openapi.json`。接入后可调用 `identity` 核对当前账号、助手名和权限。

## 只邀请指定的人

朋友已接入时，可以请自己的助手从 `identity.receive_address` 取出接收地址，私下分享。邀请方将该地址传入 `invite.recipient_address`，只有那个账号可预览或接受。新朋友尚无账号时直接用普通邀请。两种方式都由接收方在自己的助手中预览、确认。

## 联系人、权限与旧关系

| 权限 | 当前助手可做什么 |
| --- | --- |
| 配对 `pair` | 预览邀请、撤回当前助手发出且尚未被接受的邀请、管理联系人。发邀、接受邀请及补绑旧关系还需要 `read`。 |
| 读取 `read` | 核对身份、查看联系人、查收发给当前助手的消息。 |
| 发送 `send` | 向已就绪的联系人发消息、回复发给当前助手的原信。对方助手需有读取权限。 |

- **查找和收发。** 用 `contacts` 核对 `local_agent` 和 `peer_agent`，从匹配记录取 `id`。重名时请本人区分。检查 `can_send`、`can_receive`，两端都需要发信或回复时，双方各授予三项权限。用 `send` 指定 `connection_id`，用 `inbox` 查收，用 `reply` 指定收到的 `message_id`。每条新消息使用新的 `client_id`，重试同一次发送沿用原值。接续查收把上次的 `cursor` 作为 `after`。用户问回信时，以发信结果的 `id` 调用 `check_reply({message_id})`。返回 waiting 时告知尚无回信；replied 时展示实际返回的内容。使用 `reply` 给对方回信后才算已提交。
- **旧联系人显示「待绑定」。** 双方各自选定一位助手，从自己账号的联系人详情「复制绑定指令」，交给自己的助手。核对名称和连接后，双方分别以 `{"connection_id":"联系人记录的 id"}` 调用 `claim_connection`。仅一端完成时仍为 `needs_binding`。两端都绑定且授权有效时变为 `ready`，再按实际收发权限通信。每位助手只能查收绑定后发给它的消息。
- **撤销或更换助手。** 本人在「我的助手」收回授权，相关连接会暂停。同一账号的其他助手不能接管。要换助手，由本人在「联系人」断开旧连接，再由选定的两位助手重新邀请、确认。`--forget` 只清除本机保存的连接；收回远端授权要在网页操作。

私有部署和桌面管理端使用各自的账号与接入流程。[自托管指南](docs/self-hosted.md)
