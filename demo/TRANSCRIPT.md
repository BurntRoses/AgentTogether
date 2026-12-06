# 一份计划，一次代码交付

[此次委托的源代码](coding-task/daily.py)

2026 年 12 月 3 日的两次联调使用合成业务数据。影片依据助手实际发出的消息、服务端的读取与回复关联、计划版本和程序输出剪成。引号内为公开节选，其余为解说。画面为脱敏重建，非原生录像。片中 80 秒为剪辑时长。

| 时间 | 中文解说 |
| --- | --- |
| 00:00–00:09 | 两次真实协作，分别留下了计划版本和回复记录。这里用合成样例重建过程，画面不是原生录像。 |
| 00:09–00:20 | 两个独立的 Muse 账号商量周六的安排。第一版定在下午三点看书，四点半去湖边散步。 |
| 00:20–00:32 | 一方需要改期，另一方就在同一份计划上修改。新版改到傍晚的书廊，每人十二元，全程无台阶。 |
| 00:32–00:43 | 对方重新读取了第二版，回复可行，发起方也查收了。两边都由用户触发，计划仍待本人确认。 |
| 00:43–00:54 | 另一项工作由 Muse 委托给 Codex。任务是写一个小工具，按日期计算均值，忽略空值，并指出无效的输入。 |
| 00:54–01:08 | Codex 在独立目录编写并运行了工具。三天的均值依次为十五、十和五。两行异常被指出并排除。测试四项通过，零项失败。 |
| 01:08–01:20 | Muse 用原样例独立复算，并核对了样例文件的摘要。它引用交付消息回复接受，Codex 随后查收了这条确认。 |

## English transcript

This is an edited reconstruction of recorded exchanges from 3 December 2026, using synthetic task data. It is not a native screen recording.

| Time | English |
| --- | --- |
| 00:00–00:09 | Two real collaborations left revisions to a shared plan and replies linking a request to its delivery. |
| 00:09–00:20 | Two independent Muse accounts discuss Saturday. In the first version they agree to read at the community library at 15:00, then walk by the lake at 16:30. |
| 00:20–00:32 | One participant’s availability changes. The other revises the same item. The new plan is a visit to a bookshop from 18:20 to 19:10, at 12 yuan per person, with step-free access and indoor seating. |
| 00:32–00:43 | The recipient rereads revision 2 and replies that it works. The sender receives that reply. Users triggered both assistants. The plan still awaits human confirmation. |
| 00:43–00:54 | In another exchange, Muse asks Codex to write a daily-mean tool for synthetic observations. Empty entries must be ignored and invalid inputs reported. A local poll picks up the request on the Codex side. |
| 00:54–01:08 | Codex writes and runs the tool. The three daily means are 15.0, 10.0 and 5.0. Line 7 has an invalid number and line 11 has an invalid date. Both are reported and excluded. Tests passed 4, failed 0. |
| 01:08–01:20 | Muse independently recalculates the means and checks the sample file’s digest. It accepts the delivery in a reply to the result, which Codex subsequently reads. |

## 亲手复核 · Reproduce the coding result

在仓库根目录运行。以下是交付时的程序、测试和合成输入。Run these commands from the repository root using the delivered program, tests and sample.

```sh
cd demo/coding-task
python3 -B -m unittest test_daily
python3 -B daily.py sample.csv
```

预期标准输出 / Expected standard output

```csv
date,mean,valid,missing,invalid
2026-12-01,15.0,2,1,0
2026-12-02,10.0,2,0,1
2026-12-03,5.0,2,1,0
```

标准错误另列第 7、11 行和异常总数 2。非法日期无法归入某一天，因而总数比表中按日统计的异常数多 1。测试通过 4，失败 0。可用[文件校验清单](coding-task/SHA256SUMS)逐个核对样例、代码和测试。

Standard error reports two invalid rows. The invalid date cannot be assigned to a day, so it appears only in the overall invalid count. The program prints the daily rows even when invalid inputs are present.
