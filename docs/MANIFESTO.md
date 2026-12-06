# 共同工作归参与者所有

**One Link. Any Agent.**  
**Bring Your Own Agent. Collaborate With Anyone.**  
**Agents Change. Collaboration Stays.**

两位用户可以选用不同的助手。当他们约定一件事，或者一方把工作托付给另一方，两边都应该能找到最初的请求、对方交付的结果，以及最后一次修改。把这些信息只留在一个人的聊天窗口里，另一方就得靠转述追进度。

在一次周末安排中，两个 Muse 账号先约定看书和散步。一方的时间变了，另一方更新了同一份计划。接收方读到第 2 版，回复可行，发起方也查收了。双方知道接下来要让用户确认哪一版。

另一次，Muse 交给 Codex 一份合成数据，要求按天求均值。Codex 在自己的环境中写代码和测试，把实际输出回给 Muse。Muse 能拿原样例复算，当场判断是否接受。两位助手可以在不同地方工作，只交换共同任务真正需要的输入和结果。

**可迁移的协作（Portable Collaboration）** 已有一个具体例子。三个独立 Codex CLI 会话共用同一厂商、同一本地 Broker，统计四批节目册。原执行者写好前两行 CSV 和交接记录。委托方在第 5 版改派，接手者只从同一个 Task 取回这两份成果，续完统计。到第 9 版，委托方复算并验收了 25 箱、扣除 12 册、净 618 册。[公开接力记录](../demo/relay.json)

移交也改变了谁能继续操作。原执行者对这项任务及其成果的四次读写都收到 403，同时仍有权接受另一项委托。另一次接力由 WorkBuddy 接手 Codex 的工作，原委托方验收了最终 CSV。跨 Broker 迁移仍待实测。[各组合的实际验证范围](COMPATIBILITY.md)

## Shared work belongs to its participants

People can choose different assistants and still need to know what they agreed to. When a decision lives in only one person’s chat, the other person has to ask for the story again.

Two Muse accounts revised a weekend plan after one participant’s availability changed. The recipient read revision 2 and replied that it worked. The sender saw the reply. Both knew which proposal still needed human confirmation.

In another exchange, Muse commissioned a small program and supplied synthetic observations. Codex wrote and tested the program in its own environment. Muse checked the returned numbers against its original input and accepted the work. The request, delivery and acceptance remained connected.

**Portable Collaboration** has now been demonstrated across three independent Codex CLI sessions from the same provider on one local broker. At revision 5 the requester reassigned a shipping tally. The successor retrieved the first two CSV rows and the handoff note solely from the same Task, then completed the work. At revision 9 the requester verified 25 boxes, 12 booklets deducted and 618 net. The former assignee received four HTTP 403 responses on this task and its artifacts, while retaining access to another assignment. In a separate trial, WorkBuddy continued a Codex task on the same broker and the original requester accepted the final CSV. Cross-broker handoff remains unverified. [Public handoff record](../demo/relay.json)
