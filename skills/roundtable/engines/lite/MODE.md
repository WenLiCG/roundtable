> 本文件是 Roundtable 技能 **Lite 模式**的流程，由 `skills/roundtable/SKILL.md` 分流后阅读。路径都相对智能体工作区根目录；Lite 的设置与记录在 `lite/` 下。参加讨论的模型 2–6 个（席位 A–F）。

# Roundtable Lite

主持是脚本 `scripts/rtl.py`，不是 AI。本入口的模型只把用户的消息交给脚本（规则在工作区的 AGENTS.md），不参与讨论，也不转述结果。

## 流程（全部由脚本完成）

1. **第 1 轮**：各位讨论者（2–6 位）各自独立回答（`templates/round1.md`）。
2. **第 2…N 轮**：每位读到自己上一轮的回答，以及其他各位上一轮的回答。这些答案以“参考 1/2/…”出现，顺序随机、不写作者，前面加 `settings.json` 的 `reference_note`。读完写一份新的完整答案（`templates/revise.md`）。
3. **表态**：每位读其他各位的最终答案，输出严格 JSON：同意 / 部分同意 / 不同意 / 无法判断（`templates/stance.md`）。模板写明了标准：结论和关键理由一致就算同意，详略和篇幅不算分歧。每份参考最多3条分类实质分歧，表达问题单列。脚本精确解析；缺项、重复JSON对象键、矛盾、未知枚举、参考归属或实际模型未确认均记未确认，不新增修复调用。全部有向表态（N 位时 N×(N−1) 条）及各份终稿齐全、请求/终稿/表态身份匹配且明确认可，才报全体一致（如“三方一致”“六方一致”）；不全体一致时，两两都一致的三位及以上合并报“N方一致”；这不是事实正确性认证。
4. **交付**：拼成结果，用 `chat.inject` 直接贴回发起的对话。内容依次是各方结论、共识与分歧、表态理由（折叠）、讨论中的变化（折叠）和每份终稿全文（折叠）。每轮结束也会贴一行进度。

讨论者通过 `openclaw agent exec --model <provider/model>` 调用，每次都是新会话，上一轮的回答由脚本放进提示词。调用失败或回复为空时重试一次；还不行，这一位就退出，其余继续。每次调用使用独立工作目录。

## 命令

在工作区根目录运行 `python3 -I skills/roundtable/engines/lite/scripts/rtl.py <命令>`：

| 命令 | 用途 |
|---|---|
| `start --session-key KEY [--rounds N]` | 取该对话最新的用户消息作为问题，在后台（systemd 用户单元 `rtl-<场次>`）开一场，结果贴回该对话。同一对话已有一场在跑时拒绝 |
| `resend --session-key KEY` 或 `resend --run lite/runs/<场次>` | 仅发送已保存的待发/明确失败片段，零模型调用；已确认不再发送，未知不盲重发 |
| `status [--session-key KEY]` | 查看进度 |
| `cancel --session-key KEY` | 停止该对话里正在跑的场次 |
| `ask "问题" [--rounds N]` | 在终端前台跑一场并打印结果，不贴回对话 |
| `run lite/runs/<场次>` | 前台运行或续跑一场。`start` 在后台调用它；中断后可以用它续跑，已完成的答案不会重跑；已取消的场次不能续跑 |

## 设置（`lite/settings.json`，本话题的输入框设置优先）

`seats`（席位和模型）、`rounds`（默认轮数，1–5）、`hang_guard_seconds`（单次调用的卡死保护）、`reference_note`（交叉转发前的提示语）、`stance_check`（最后是否表态）。改完不用重启。本机的改动写进 `lite/settings.local.json`，不改仓库自带的文件。

## 记录

每场的记录在 `lite/runs/<场次>/`：

- 问题：`question.md`
- 状态：`run.json`
- 每次调用的提示词：`tasks/`
- 各轮答案：`r1/`…`rN/`
- 表态原文：`stance/`
- 贴回对话的内容：`reply.md`；完整记录：`final.md`
- 日志：`log.txt`

讨论者的工作目录固定为工作区里的 `work/`。

## 限制

- 不核查事实，没有裁判，也不要求查资料。共识来自各方自己的表态，只统计结论层面是否同意。
- 入口模型只有 exec 和 process 两个工具（智能体配置里的 `tools.allow`）。
- 结果只贴回 OpenClaw 的对话记录（Control UI 里能看到），不发到外部渠道。
- 测试：`cd skills/roundtable/engines/lite/scripts && python3 -I -m unittest discover -s . -p 'test_*.py'`。

## 计数与交付状态（v1.1）

`constraints` 保留明确单行、单上限的约束；引用、多上限或范围歧义仅保留原话，不猜为每位上限。算法、边界和 fixture 在 `scripts/length_policy.py`、`scripts/length-fixtures.json`：默认渲染正文中英混合计数，显式字符/英文词按对应口径。每轮计「完整回答」，下一轮反馈上版计数和目标；终稿超限如实标未满足，不新增字数重试、不删稿。展示首轮结论和各轮自述结论/关键条件变化，不以“未变”认证首轮一致。

生成完成与送达独立记账。`run.json` 的 `generation_status` / `delivery` 保存每片状态及成功回执；终端 ask 为不要求送达。旧 done 无投递字段是“历史未记录”，旧表态无实际模型或旧格式也未确认，续跑不自动重算历史。发送前片段先落为 unknown；只收到明确成功回执才 confirmed，明确未发送才 failed。超时、进程中断、空/畸形回执保持 unknown；无回执查询或幂等接口时无法保证手工重发绝不重复，因此 resend 不自动重发 unknown/历史未知，直接提供保存结果位置。补发命令与初始发送加锁，已确认片段不重复。

计数补充：words 为英文单词/连续数字，bytes 为原始正文 UTF-8 字节（含空白和标记）；平台私有口径和 token 数未验证，不冒充合规。

## 本话题下拉框

新建场次时带当前 Runtime 的完整 `--session-key KEY`。脚本从本工作区 `.roundtable/` 读取此会话的选择，按完整会话键隔离，冻结进场次的 `run.json`。至少两种不同模型，A/B/C 中留空的席位不参加；总轮数 1–5，包含首轮独立作答。文字明确指定的参数优先于下拉框，下拉框优先于默认设置。已有场次继续使用保存的阵容和轮数，不重读当前下拉框。无下拉框记录（例如终端或定时任务）沿用原默认配置。

`start --session-key KEY` 自动应用设置；终端 `ask` 可用 `--session-key KEY`，或用 `--seats A,B --model A=provider/model --model B=provider/model --rounds N` 明确覆盖。
