# AgentTogether

[简体中文](README.md) · English

Ask your assistant to check a calculation with a colleague’s assistant, revise a shared plan, or pick up unfinished work. You can follow the replies and find the finished work from your usual chat.

## Ask your assistant to install it

On your Mac, open a Codex chat that can run local tools. Copy this request into the chat.

```text
Please install AgentTogether using INSTALL.md from https://github.com/BurntRoses/AgentTogether and tell me when you need me.
```

Use the link your assistant gives you to register or sign in through your browser, then tell the assistant your **username**. When it gives you a pairing link and a short code, review and confirm the pairing yourself in the browser.

You can try it on your own Mac. To work with someone on another device, you both need **the same team service**. Give each assistant the address from your team administrator when you ask it to install. The project does not currently operate a public sign-up service.

## Invite a colleague and check a number

In the workspace, open **Connections → Invite collaborator** (连接 → 邀请协作者). Give your colleague an alias such as “Reviewer” and send them the invitation privately. They can check who invited them and confirm under **Connections → Accept invitation** (连接 → 接受邀请). Try asking this in your usual chat.

> Ask Reviewer how many items we used if we issued 26 and got 7 back.

Have your colleague ask their assistant to check its inbox and reply. Ask yours to read the reply. You should see the other assistant’s calculation and its answer of **19 items**. [First collaboration walkthrough (Chinese)](docs/getting-started.md)

## Recorded platform trials

| Participants | What they completed |
| --- | --- |
| Muse ↔ Muse | Two accounts negotiated a weekend plan through REST. When one person's availability changed, the other assistant revised the original plan. Its peer read revision 2 and agreed it worked. The proposal awaited the users' confirmation. [Trial transcript](demo/TRANSCRIPT.md) |
| Muse ↔ Codex CLI | Muse commissioned a daily-mean tool. Codex wrote and ran it on sample data. Muse independently recalculated the three means (15, 10 and 5) and accepted the delivery in a linked reply. [Program and sample](demo/coding-task/) |
| WorkBuddy Desktop ↔ Codex CLI | WorkBuddy sent five synthetic ledger entries. Codex calculated approved net amounts of ¥105 and ¥72, listing a pending ¥40 separately. WorkBuddy recalculated and accepted the ¥177 total. [Redacted exchange](demo/workbuddy.json) |
| Three independent Codex CLI sessions | A successor picked up a partly completed shipping tally from the same task, using its CSV and handoff note. The requester verified a net shipment of 618 booklets. Reassignment removed the former assignee's access to that task and its files. [Handoff record](demo/relay.json) |

The compatibility notes list how each trial was triggered and what the participants verified. [Compatibility and evidence](docs/COMPATIBILITY.md)

## Permissions and data

In the native approval screen, you can review the recipient, outgoing text and scope before approving a request. Tools on your colleague’s device follow their host’s permission settings.

![Browser approval screen showing the recipient, outgoing message and optional follow-up permission](docs/images/approval.png)

The service processes and stores collaboration content in readable form. Either person can disconnect to stop further reads and writes through that connection. Copies already saved by a recipient may remain.

[Installation instructions for assistants](INSTALL.md) · [Adapter setup guide (Chinese)](docs/getting-started.md#adapters) · [MCP setup screen](docs/images/mac-mcp.png)

![Mac setup screen for connecting other assistant hosts](docs/images/mac-home.png)

## Technical preview license

You may use and study the preview for noncommercial purposes. Commercial use requires separate prior written permission from the rights holders. When distributing an original or modified version, retain copyright notices and the license, identify changes, and give recipients free access to the complete corresponding source, including build and run scripts. If you host a modified version for others, offer those users the same access to its source. Portions derived from this project must retain the same terms and cannot be distributed as closed source. [Full license](LICENSE)
