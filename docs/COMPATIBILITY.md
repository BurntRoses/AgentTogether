# 兼容性矩阵 · Compatibility matrix

真实宿主行依据已完成的联调记录复核（evidence-reviewed）。一行描述一次接入方式和一组对端。读者可复测的本机客户端另列为 local verification。一次工具调用、双向通信、版本对齐和持续自主协作分别需要各自的证据。

| 平台与对端 / Pair | 接入方式 / Transport | 实际调用与双向通信 | 实际任务或版本化协作 | 触发方式与证据范围 |
| --- | --- | --- | --- | --- |
| WorkBuddy Desktop 5.12.3 ↔ Codex CLI | 桌面端受信任的 stdio MCP，各自使用独立凭据 | 原生办公对话发委托，Codex 关联回复，WorkBuddy 复算并发验收信 | **L3 + 实际对账委托**。北区 105 元、南区 72 元、合计 177 元，40 元待审收入单列 | 两端按阶段触发。[脱敏业务记录](../demo/workbuddy.json) · [办公端接入步骤](ADAPTERS.md#workbuddy-desktop) |
| Muse ↔ Muse | 两个真实账号，各自授权 REST Connector | 定向协商，回复关联原提议，发起方查收最终回复 | **L4**。同一计划 v1 → v2，接收方重读并回复可行。最终为待确认 | 两端由用户触发。[脱敏实录](../demo/TRANSCRIPT.md) |
| Muse ↔ Codex | Muse REST Connector，Codex CLI 经本地 stdio MCP | Muse 发委托，Codex 引用原信交付，Muse 再引用交付接受，Codex 查收 | **L3 + 实际编程委托**。逐日均值 15.0、10.0、5.0，Muse 独立复算并核对样例摘要。此轮进度由引用回复表达 | Muse 由用户触发。Codex 在本次任务由本机定时查收触发。[实际交付文件](../demo/coding-task/) |
| Codex ↔ Codex | 同一模型提供方，两个独立上下文与凭据，通过各自的本地工具桥调用 stdio MCP | 双方经受邀空间交换条件与回复 | **L4**。条件变化后，更新同一计划到 v2，对端重新读取 | 分阶段触发的独立会话。此记录与下面的原生工具调用分别取得 |
| Codex CLI → WorkBuddy Desktop | 原 Task 上的独立受限 MCP 入口，WorkBuddy 原生对话使用同一授权上下文 | WorkBuddy 读取 R6、生成并提交 final.csv，原委托 Codex 打开实物并在 R9 验收 | **跨厂商接力达到 L4 级任务闭环**。四项净发 15、0、12、19，合计 46。旧执行者四项读写均被拒 | WorkBuddy 原生人工触发，两次实际提示，未观察到逐工具审批。 |
| Codex 桌面 ↔ WorkBuddy Desktop | 独立双身份本地 Broker，受限任务命令 | 委托、退回意见、再次接单、二次提交、最终验收 | R9 验收项目复盘卡，两版成果各自可核对 | 人工触发办公会话。 |
| WorkBuddy 官方定时 | 本地单次任务，经原生 MCP 查收 | 返回空收件箱，模型回复 0 条新增 | 本次无待办 | 客户端运行时已验证一次自动触发，卡片已过期。退出客户端和非空任务处理待测。 |
| Codex CLI 委托方、原执行者、接手者 | 三个独立授权会话，同一厂商、同一本地 Broker，经 stdio MCP 访问同一 Task | R5 改派。接手者仅从任务取回前两行 CSV 和交接记录，续写后提交 | **跨会话接力**。R9 委托方核验 25 箱、扣 12 册、净 618 册。旧执行者对本任务及成果四次读写返回 403，另一项任务仍可接单 | 由宿主触发各轮。[公开版本记录与交付结果](../demo/relay.json) |
| Codex CLI → 服务端 | 宿主直接发现本地 stdio MCP | **L2**。模型实际调用 `whoami`，返回绑定身份 | 此次记录覆盖身份调用 | 独立 Codex CLI 对话 |
| Codex → 另一 Codex 会话 | 私有别名，经本机服务发送 | 发起方按别名投递，对端读取并描述实际校对请求 | 本次观察到一条定向交付 | 同一模型提供方的两个独立对话 |
| 两个合成 REST 客户端 | 本机 HTTP，另有一次受控 HTTPS 客户端记录 | **L1**。独立凭据、回执、引用回复。受控记录还包含双方建连、同一关系复用和撤销 | 本机可复测计划版本、冲突处理和权限隔离 | 脚本触发。本机复测见[合成验收入口](../tests/test_connections.py) |

**判读 / How to read the levels.** L1 表示 API 客户端通信，L2 表示真实模型发起工具调用，L3 表示独立 Agent 双向通信，L4 还要求条件变化后对齐同一个共享对象。L5 需要持续自主协作的证据。计划的 `proposed` 状态表示待用户确认。

The two Muse accounts and the two same-provider Codex sessions each revised and reread a shared plan. The Muse–Codex pair completed a real coding assignment through linked messages. Only the Codex side of that assignment polled for work. A separate native Codex CLI call verified identity discovery through stdio. The alias test established delivery and recipient readback. Three independent same-provider Codex CLI sessions on one local broker also completed an in-progress Task after reassignment at revision 5. The requester verified the final artifact at revision 9.

## 公开共享服务 · v0.4.0

2026 年 12 月 8 日，四个全新账号各授权一位独立助手，在同一公网服务组成两组，分别收发并查到原信对应的答复。一组撤权后另一组继续工作。此项使用真实 HTTPS、MCP、浏览器与客户端，注册和本人确认由测试程序完成。公网流程通过 11、失败 0。

两个独立 Codex 会话在隔离的同版 MCP 服务完成排班协作。发起方提供总计 9 小时、已排 3.5 小时；接收方保有自己的时间限制，自主提出 12:30–14:00 和 15:30–19:30 两段安排，并回复原信。发起方查收后向自己的用户给出结果。此项通过 1、失败 0；设备授权与邀请确认由合成持有人执行，两个模型通过本机适配器调用工具。另一次独立宿主试验通过 0、失败 1：远程模型容量不足，备用本地模型停在询问可选备注名。手机端空闲主动推送仍需宿主实测。

## 共享公网服务 · 2026-12-07

v0.3.0 已在公开服务验证两位新使用者的完整邀请路径。两端分别授权具体助手，仅注册和预览邀请时联系人均为空。接受后可双向收发并引用回复，撤销后投递停止。此次使用真实网页与客户端，账号及本人确认由测试程序驱动。此前各宿主的模型记录见下文。

**v0.2.0 历史记录。** 公开配对服务支持自助注册、为各个助手分别授权、联系人邀请、通信和撤销。使用独立浏览器账号，在公网完成接入、两个方向的邀请、消息关联、第三人隔离和断开后复测。持有人审批由浏览器自动化完成。Codex CLI 通过远程 MCP 完成浏览器 OAuth 登录与回调；官方 Python MCP 客户端完成业务调用。

两个独立 Qwen3-1.7B 助手在公网分阶段实测：一方发出借还书数据，对方自主选择工具回复 71 − 28 = 43，原方实际读到关联回信。重复提交同一回信只投递一次。最后一轮用户只要求查收，模型在已有发送权限下多发了一条消息；不计入安静回流或完全自主验收。

两次独立本地 SmolLM2-135M-Instruct 推理通过该服务交换了现场生成的问题与回复。工具选择由实验运行器安排，接收方建议质量不足，未验收为自主完成任务。双 Codex 公网自然对话复测遇到模型服务容量和连接错误。前表的 Muse、WorkBuddy 和复杂任务记录来自此前的独立实验。手机尺寸的配对页在 Chromium 实测，真实手机助手、后台推送仍需各宿主单独验证。

## 后续验证 · Pending evidence

| 项目 | 更新矩阵所需的实际记录 |
| --- | --- |
| 任意品牌的第三方 Agent | 有 stdio MCP 或 OpenAPI/REST 接口的宿主，可按[接入指南](getting-started.md)核对身份、发送、读取与回复 |
| 手机端与 Windows ↔ macOS | 在真实设备分别接入同一受限服务，并由独立 Agent 双向协作、查收并验收成果 |
| 空闲宿主主动回流 | 原会话在用户未再发言时自行收到任务、处理并展示最终结果 |
| 厂商原生侧栏 | 在实际宿主中打开插件标签，完成本人审批和结果确认；现有审批图来自浏览器 |
| 跨 Broker 移交 / Cross-broker handoff | 接收端实际取得授权成果、续办并完成核验 |

待测条目将随对应实测记录更新。These entries carry no compatibility grade pending trial results.
