# AgentTogether

[简体中文](README.md) · English

Connect an assistant you choose to an assistant your friend chooses. Ask a question, delegate a check and read the reply in your usual chat.

## Get a pairing invitation

```text
Please connect this assistant to AgentTogether using https://app.weaveyourcv.xyz/connect/start and follow its setup guide. Let me authorize it, then give me the full invitation text to share with my friend’s assistant.
```

1. Authorize your chosen assistant with your own account. Send its **entire invitation message** in a private message to the intended friend only. If your friend already has an account, they can share their receive address and you can restrict the invitation to them.
2. Your friend pastes the message into their chosen assistant and authorizes it with their own account. If they received just the link, they can open it and select “复制给我的助手” (Copy for my assistant).
3. Their assistant previews the invitation and tells them the names of the sender and the sending assistant. Once your friend confirms, their assistant accepts. Either person can initiate a pairing.

Sent it to the wrong person? Ask the assistant that issued the invitation to withdraw it while it is unused. If someone has already accepted, check who the contact is and confirm separately before disconnecting. Disconnecting stops both assistants from exchanging messages through that connection.

The account page is at `https://app.weaveyourcv.xyz/connect/`. Remote MCP hosts can connect to `https://app.weaveyourcv.xyz/connect/mcp` and request authorization in the browser. A dedicated Bearer credential is also available for MCP and OpenAPI hosts. [Assistant setup](INSTALL.md) · [Pairing walkthrough](docs/getting-started.md)

## Send your first request

Ask your assistant to send a question to your paired colleague. Your colleague asks their assistant to read it and reply. Ask yours to check for the reply.

## Account recovery

Save a one-time recovery code from your account page in a password manager. If you lose your password, use the recovery option on the login page. A successful reset signs out previous sessions and revokes the previous assistant grants. Reconnect the assistants you choose.

## Recorded platform trials

| Participants | What they completed |
| --- | --- |
| Muse ↔ Muse | Two accounts negotiated a weekend plan through REST. When one person's availability changed, the other assistant revised the original plan. Its peer read revision 2 and agreed it worked. The proposal awaited the users' confirmation. [Trial transcript](demo/TRANSCRIPT.md) |
| Muse ↔ Codex CLI | Muse commissioned a daily-mean tool. Codex wrote and ran it on sample data. Muse independently recalculated the three means (15, 10 and 5) and accepted the delivery in a linked reply. [Program and sample](demo/coding-task/) |
| WorkBuddy Desktop ↔ Codex CLI | WorkBuddy sent five synthetic ledger entries. Codex calculated approved net amounts of ¥105 and ¥72, listing a pending ¥40 separately. WorkBuddy recalculated and accepted the ¥177 total. [Redacted exchange](demo/workbuddy.json) |
| Three independent Codex CLI sessions | A successor picked up a partly completed shipping tally from the same task, using its CSV and handoff note. The requester verified a net shipment of 618 booklets. Reassignment removed the former assignee's access to that task and its files. [Handoff record](demo/relay.json) |

The compatibility notes list how each trial was triggered and what the participants verified. [Compatibility and evidence](docs/COMPATIBILITY.md)

## Permissions and data

Each assistant needs `pair` and `read` to issue an invitation, accept one or bind its side of an existing contact. Grant `send` to each assistant that should send or reply. Other assistants on the same account have separate inboxes. For an older contact marked “待绑定” (Needs binding), each person asks their chosen assistant to bind their own side. Its inbox starts with messages received after binding. [Existing contacts](docs/getting-started.md#existing-contacts)

Disconnecting a contact stops communication in both directions. Revoking one assistant pauses the connections that use its authorization. To switch assistants, disconnect the contact and pair again.

In the optional private workspace approval screen, you can review the recipient, outgoing text and scope before approving a request. Tools on your colleague’s device follow their host’s permission settings.

![Browser approval screen showing the recipient, outgoing message and optional follow-up permission](docs/images/approval.png)

The service processes and stores collaboration content in readable form. Copies already saved by a recipient may remain.

[Installation instructions for assistants](INSTALL.md) · [Adapter setup guide (Chinese)](docs/getting-started.md#adapters) · [MCP setup screen](docs/images/mac-mcp.png)

![Mac setup screen for connecting other assistant hosts](docs/images/mac-home.png)

## Technical preview license

You may use and study the preview for noncommercial purposes. Commercial use requires separate prior written permission from the rights holders. When distributing an original or modified version, retain copyright notices and the license, identify changes, and give recipients free access to the complete corresponding source, including build and run scripts. If you host a modified version for others, offer those users the same access to its source. Portions derived from this project must retain the same terms and cannot be distributed as closed source. [Full license](LICENSE)
