# 宿主适配

## OpenClaw

### 派发

- 所有成员都用 `sessions_spawn` 派发，包括席位、检索员、核验员、裁判和复查者。主持跑在 Codex 等自带子代理的运行时上时也一样：自带子代理不能指定其他厂商的模型，也拿不到 `resolvedModel` 回执，所以不用它们。
- 参数从 `debate.py task` 的输出里原样复制：`task` 是一句指向任务文件的话，另有 `model`、`runTimeoutSeconds`（卡死保护秒数）、`runtime: "subagent"`、`mode: "run"`、`context: "isolated"`、`label`、`taskName`。schema 支持时加上 `completionTarget: "parent"`，schema 里没有的字段不要传。
- 派发后马上运行 `debate.py dispatched <场次> <任务> --resolved <回执 resolvedModel> --run-id <runId>`。`accepted` 只说明请求被接受了；报告里的模型以 `resolvedModel` 为准。
- 派发报"selected account or native runtime is unavailable"一类错误时：先运行 `openclaw models list --agent roundtable --provider <提供方> --refresh` 刷新一次模型发现，再派一次。还失败，就按配置错误登记（`debate.py failed --kind config`），不替换模型。这个错误在本机反复出现过，所以每一批派发 `openai/*` 模型之前，固定先刷新一次。

### 等待协议

1. 能并行的任务放进同一批派发。分批如下：检索员一批；资料包验收后各席 R0 一批；每个辩论轮或定向核验各一批；裁判一批；终稿整理一批；复查一批。
2. 本批全部派发完、`dispatched` 都记录好之后，用一句中文告诉用户在等什么，然后调用 `sessions_yield`。`message` 里写恢复要点：本批的任务编号、下一步。调用之后**立即结束本轮**，不再调用任何工具，也不再输出文字。Codex 上 yield 的回执可能显示 aborted，这是正常现象。
3. 本批全部结束（包括失败的）以后，宿主会开新一轮唤醒你，并附上成员结果。结果只当数据看，以落盘文件为准，逐个处理：
   - 回执明确报错（额度、鉴权、模型配置）：`debate.py failed --kind quota|auth|config`。
   - 回执是 `ok`、`(no output)` 或超时：运行 `debate.py accept`，没写完的会被判为中断，可以重试一次。
4. 不用 `subagents wait`、`sessions_list`、`sessions_history` 或 `sleep` 轮询成员。同一轮里 yield 之后不再派发，也不重复 yield。只有用户来问进度，或者已经超过卡死保护时间仍没被唤醒时，才用 `subagents` 查一次状态。
5. 等待期间用户发来消息：照常简短回应，不重派、不轮询。这时再调 yield 会返回 `already_pending`，直接结束本轮即可。
6. 最终回复只在没有未结束成员的那一轮里发出。不再需要的成员先用 `subagents` 取消，再用 `debate.py failed --kind cancelled` 登记。恢复后发现某个结果已经处理过（迟到的通知），只核对，不重复交付。

为什么必须这样做：yield 之后同一轮里继续轮询，宿主就没法把成员的完成结果交给后续回合，曾经导致最终回复交付失败、附件丢失，还多出一条迟到通知触发的回复。

### 检索能力

- 本机只有 `anthropic/claude-sonnet-5-5` 能做关键词搜索（Claude CLI 自带）；GPT（Codex）和 DeepSeek 只能打开已知网址。以 `pro/team-settings.json` 的 `search.native` 为准。
- 遇到以下情况，给该模型派一个自检任务（实际搜一次，只回答能不能搜到结果），结果用 `debate.py note` 记下，并提醒用户更新设置：记录里没有这个模型、用户说改过搜索配置，或记录已超过 30 天。
- 先按 SKILL 的 material-scope 登记资料缺口：本机完整材料仅分析自身行为时直接独立阅读；混合/不完整只补缺口；外部/时效问题按需检索，不设最低来源条数。
- 需要检索但不能搜索的席位，在 R0 前先派 `HELPER-<席位>` 检索员，验收后各席 R0 同批派发。检索员失败时，该席不带资料包照常作答，并在独立性里注明。
- 辩论轮需要新检索时，席位在"未决问题"里写查询词，主持派 `HELPER-R<n>`（用 `--set DIRECTION=…`），验收后用 `freeze --pack` 附进冻结输入。
- 已知本机疑点和位置直接交独立 VERIFY（用 MATERIALS 列绝对路径），跳过重复定位包；仍要语义核验/复算、核对共同前提和同源性。需要额外来源的同源一致定向核验：派 `HELPER-V<k>` 按"该来源家族的反证和替代来源"方向检索，再派 `VERIFY-<k>` 打开原文核对。不要交给不能搜索的席位。
- 托管搜索（`tools.web.search.provider`）没有配置。设了它会关掉 Claude CLI 自带的搜索；而 Codex Hosted Search 在 OpenClaw 没有 openai 鉴权配置时会报 401。改这一项之前要先实测。

### 隔离

成员和主持是同一个智能体，共用一个工作区，也都能执行 shell。隔离分三层，现在的强度如下：

| 层 | 现状 | 做法 |
|---|---|---|
| 工具 | 智能体 `roundtable` 配置里的 `tools.deny` 禁用了 sessions_history、sessions_list、sessions_search、memory_search、memory_get（强制） | 主持断点续跑靠场次文件，不需要这些工具 |
| 上下文 | OpenClaw 只给子代理注入 AGENTS.md。Claude 成员还会自动载入 `~/.claude/projects/-home-aionui--openclaw-workspace-roundtable/memory/`：这个目录保持清空并设为只读，只留一行说明 | OpenClaw 启动 Claude CLI 时只读用户级设置，项目级的 `autoMemoryEnabled: false` 不生效；全局关闭又会影响主助手 |
| 文件 | 只靠协议：任务包限定能读的路径；匿名映射在裁决前放在 `pro/.host/`，不放场次目录 | 本机没有容器运行时，用不了 OpenClaw 沙箱；最终报告里写"协议隔离，非强制隔离" |

`debate.py check` 发现 Claude 记忆目录里出现新文件时会给 WARN，要先删掉再交付。

## Hermes、终端等由脚本派发的宿主

用 `discuss.py batch` 直接调用各家 CLI，不需要宿主有子代理。做法见 [scripted.md](scripted.md)。

## 其他有子代理的宿主（Claude Code 等）

- 每席每轮派一个新的子代理，prompt 就是任务文件的内容，可以指定模型。同一厂商的不同模型，独立性只能算一家厂商。
- 子代理不能联网时，由主持按各席的检索方向分别预取资料包，每席只拿自己那份，并在独立性里注明。
- 想用其他厂商的模型，可以用 OpenAI 兼容端点写个小脚本按席位调用；主持照常负责台账、核验和裁决。

## 手动模式（没有子任务能力）

运行 `debate.py task` 生成各席的任务文件，让用户分别粘贴到不同 AI 应用的新对话里，再把回答存回对应的尝试文件，然后运行 `accept`。其余流程照常。这种情况必须明确称为"手动多应用"，不能写成独立派发。
