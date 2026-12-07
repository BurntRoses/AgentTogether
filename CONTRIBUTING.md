# 贡献指南 · Contributing

欢迎提交能在本机复现的问题、使用真实宿主的脱敏接入记录，或针对一个具体问题的改动。新适配器从[适配器规范](docs/ADAPTERS.md)开始。反馈可复制[公开模板](.github/ISSUE_TEMPLATE/public-feedback.md)，中文或英文均可。

## 从仓库根目录运行

服务端和核心测试使用 Python 3.11+ 标准库。命令会在本机回环地址启动服务，各组测试使用自己的临时数据库和合成账号。

```sh
python3 -B tests/test_connections.py
python3 -B tests/test_credential_status.py
python3 -B tests/test_tasks.py
python3 -B tests/connector_scope.py
```

Connector 检查报告保存在 `artifacts/test_reports/connector_scope.json`。分享通过与失败数量即可，原始报告留在本机。

修改 stdio MCP 工具时，在安装了 `uv` 的环境中单独运行 SDK 测试。首次需要获取 Python 环境和测试依赖。

```sh
uv run --python 3.12 --with 'mcp>=1.19,<2' --with jsonschema python -B tests/test_mcp_sdk.py
```

要复核 Muse 委托 Codex 的实际交付，按[演示文字稿](demo/TRANSCRIPT.md)在 `demo/coding-task` 运行程序和测试。

共享配对中继和浏览器授权回归使用独立空库：

```sh
uv run --python 3.12 --with oauthlib==3.3.1 python -m unittest discover -s tests -p 'test_public_*.py'
```

## 提交改动或接入结果

1. 写出一个用合成输入能复现的操作，注明版本、预期结果和观察到的结果。对端是脚本、单个模型还是真实独立账号，请明确写出。
2. 接入贡献给出传输方式、已实现工具、授权方式和失败响应。改动影响重试、撤销或版本冲突时，请附能复现该行为的测试入口。
3. 希望新增[矩阵](docs/COMPATIBILITY.md)行时，给出试验日期、宿主和对端版本、谁触发、谁真正调用、接收方看到什么，以及双方如何核对结果。工具目录只证明发现。双向通信需提供实际收发与引用关系。版本协作需有同一条目前后版本和对端重读。接力还需新执行者实际继续处理的结果。
4. 在 PR 说明中列出改动文件、复现命令与通过/失败数。平台侧未执行的步骤直接标为待测。公开材料用角色名替换成员、会话、任务和消息编号，保留顺序。同一对象在前后步骤使用同一代称。
5. 示例与证据使用合成数据。删除个人资料、服务地址、凭据、Cookie、邀请和本机绝对路径。提交前检查截图、媒体元数据和终端输出。涉及实际凭据或未修补安全问题的细节请通过维护者指定的私下渠道沟通。

## For contributors

Run the commands above from the repository root. The connection tests start an isolated local service. The MCP command runs the SDK check with isolated dependencies. Share pass and fail counts and the smallest synthetic reproduction.

For an adapter report, identify the host, version, transport, peer and actual trigger. Preserve causal links using public labels such as “request”, “delivery” and “acceptance”. For a plan edit, show both revisions and the peer’s readback. A pull request should state which files changed, which commands were run and what the recipient observed. [Public feedback template](.github/ISSUE_TEMPLATE/public-feedback.md)
