# 文件格式

`scripts/debate.py` 按这里的格式生成、解析和检查文件。主持手写的只有 problem.md、ledger.md、final.md 的正文，以及产出型问题的合并稿；其余文件都由脚本或成员按模板写。

## 1. 场次目录

```
pro/debates/<run-id>/        run-id = YYYYMMDD-HHMM-英文短标签
  run.json                   运行清单（脚本维护，不手改）
  problem.md                 问题包；改版另存 problem-v2.md，并运行 debate.py problem-version
  ledger.md                  台账（主持写）
  log.md                     配置、匿名映射（裁决后写入）、事件记录
  tasks/                     渲染好的任务包 <任务>.a<N>.md
  packs/                     检索员资料包：B.md、C.md、r1.md、v1.md
  r0/ r1/ …                  席位稿：A.md、A.evidence.jsonl；产出型另有 A-draft.md
  disputes-r1.md …           辩论轮争议清单（主持写，freeze 缺省读这里）
  r1-input/ …                辩论轮冻结输入（debate.py freeze 生成；撤销后改名为 r1-input.cancelled）
  verify/                    摘录核对报告 r0.md 等、verdict.json、judge-input-check.txt、
                             judge-input-changes.md、targeted-<k>.md
  judge-input/               裁判材料（debate.py judge-input 生成）
  judge.md                   裁决
  deliverable/               产出型的合并交付物，只放交付物
  merge-notes.md             产出型的合并说明（逐条对应裁判清单）
  review.md                  产出型的终稿复查意见
  final.md                   交付报告
```

只给主持用的东西放在`pro/.host/` 下，不放在成员能读到的场次目录里：
- `pro/.host/<run-id>.json`：匿名映射。交付前由 `debate.py reveal` 写入 log.md，之后删除。
- `pro/.host/cache/<run-id>/`：`quotes` 和来源快照抓取的原文缓存，`index.jsonl` 记录原始网址、最终网址、抓取时间、内容哈希；没有记录或哈希对不上的缓存文件不用。

**尝试稿与代次**：每次派发都写入带尝试序号的文件，序号插在扩展名前，例如 `r0/A.a1.md`、`r0/A.evidence.a1.jsonl`、`r0/A-draft.a1.md`、`judge.a2.md`。`debate.py accept` 验收通过后，把它复制成正式名（`r0/A.md` 等）。
- 重试（`--retry`）沿用同一代；`--redo --reason …`（显式替换已验收的结果）和裁判 `--return` 开新的一代。
- 只有更新一代的通过结果会替换正式稿；同一代或更旧的迟到结果保留在尝试文件里，不覆盖正式稿。
- 只渲染、还没派发的尝试，再运行一次 `task` 会作废重渲。
- 渲染时记下任务文件和问题包的哈希（辩论轮还有冻结输入的指纹，裁判还有材料指纹）；`dispatched` 和 `check` 都会核对，被改过就拒绝或报 FAIL。派发后要改问题，另写 `problem-v2.md` 并运行 `problem-version`。

## 2. 任务编号与结束标记

| 任务 | 正式输出 | 结束标记（文件最后一个非空行） |
|---|---|---|
| `HELPER-B`、`HELPER-R1`、`HELPER-V1` | `packs/B.md` 等 | `END-OF-ANSWER <run> 检索员-B 检索` |
| `R0-A`、`R1-A`… | `r<n>/A.md`、`r<n>/A.evidence.jsonl`；末轮产出型另有 `r<n>/A-draft.md` | `END-OF-ANSWER <run> A R<n>`；草稿为 `… A R<n> 草稿` |
| `FINAL-A`（终稿整理） | `r<末轮>/A-draft.md` | `END-OF-ANSWER <run> A R<末轮> 草稿` |
| `VERIFY-1`（定向核验） | `verify/targeted-1.md`、`verify/targeted-1.evidence.jsonl` | `END-OF-ANSWER <run> 核验-1 核验` |
| `JUDGE` | `judge.md` | `END-OF-ANSWER <run> 裁判 裁决` |
| `REVIEW` | `review.md` | `END-OF-ANSWER <run> 复查 复查` |

结束标记里的场次、角色、阶段必须与表中一致，写错任何一项都不算完成；行尾多一个句号、外面包了反引号可以接受。

标题可以带编号、加粗或问号（如 `## 1. 当前完整立场`），脚本按标题名识别。一节只留着模板里的括注提示、没写内容，算空；写"无"或"（无）"算有内容。

## 3. problem.md 固定标题

`## 原始问题`、`## 问题类型`（事实核查 / 决策 / 技术设计 / 预测，另写"产出型：是"或"产出型：否"）、`## 交付要求`、`## 硬约束`（用户给的篇幅、预算、截止时间等业务限制写在这里）、`## 已知事实与日期`、`## 用户偏好`（只写用户明确说过的）、`## 参考资料`（本机资料写绝对路径；用户提供的文件放在单独目录里列出）、`## 什么算证据`、`## 预先登记`（哪些发现会改变答案）、`## 运行设置`（卡死保护等运行参数，生成裁判材料时会删掉）。

## 4. 证据文件（JSONL）

每行一条 JSON：

```json
{"id":"A-E3","claims":["A-P2"],"title":"Sub-agent tool reference","url":"https://docs.openclaw.ai/tools/subagents/tool-reference","origin":"OpenClaw 官方文档","type":"官方文档","quote":"An explicit `0` disables the timeout for that run."}
```

- `id`：本席字母（核验任务为 V<k>）+ `-E` + 序号。辩论轮接着本席上一轮的最大序号往下编，不重复使用。辩论轮里提出的新主张也一样：接着本席以前的最大主张编号往下编（`accept` 会拒绝重用旧编号的新主张）。
- 没有证据时证据文件可以是空文件；成员没建这个文件时，`accept` 按空文件处理。
- `type` 只能取：一手数据、官方文档、论文、二手报道、从业者经验、统计、观点、计算-推导、计算-数学、实测、假设、无来源推理。
- 前七类必须有 `url` 和 `quote`。`quote` 逐字照抄原文，省略的地方用"…"，不得把不相邻的句子拼成一句。工具转述的摘录加 `"note":"工具转述"`。
- 计算-推导：写 `calc`（算式或代码）和 `inputs`（所用输入的证据编号）。计算-数学：写 `calc`。实测：写 `calc` 或 `method`，并写 `result`。假设、无来源推理：在 `title` 里写清楚内容。

## 5. 台账行格式（主持写，脚本靠行首解析）

```
## 证据台账
- E7 (A-E3) | 支持 K3 | 家族 F2 | 等级 A | 直接一手 是 | 核验 存在✓ 摘录✓ 支持✓ | 摘录 "…"
- E8 (主持补充) | 反对 K3 | 家族 F5 | 等级 B | …

## 主张台账
- K3 (A-P2, B-P1) | 主张原文 | 事实 | 关键度 高 | 支持 E7,E9 | 反对 E8 | 前提 K1 | 状态 有条件（若 …）
- K4 (C-P3) | … | 设计选择 | 理由、代价、可逆性
```

- 台账编号写在行首，括号里列出对应的席位编号（`A-E3`、`A-P2`）。生成裁判材料时，脚本靠这些括号把席位编号换成台账编号，再把括号删掉。
- 一个席位编号只能写在一行里。一条主张拆成几条时，编号留在最接近原话的那条，其余写 `(主持拆分)`，并在正文里注明从哪条拆出。
- 席位立场里引用到的每个席位编号，都必须能在台账里找到对应行。确实不计权的证据，也要入账并标 D 或"未核验"。
- 只在一部分范围内适用的证据，加一栏写明，例如 `| 适用 只限 Linux`；等级不降（判定表第 2 节）。
- 也可以用表格写法：行首写 `| E7 (A-E3) | …`。
- 其他小节：`## 一致类型与分诊`；开过辩论的场次加 `## 争议清单`，以及每轮的 `## R<n> 轮间核验`。

## 6. 裁决的结论数据

judge.md 最后一节叫 `## 结论数据`，里面只放一个 ```json 代码块：

```json
{
  "claims": [
    {"id": "K1", "support": "强", "counter": "无", "scope_counter": false,
     "universal_counterexample": false, "premises": [], "label": "稳固",
     "condition": "", "evidence": ["E1", "E4"]},
    {"id": "K3", "support": "中", "counter": "无", "scope_counter": false,
     "universal_counterexample": false, "premises": ["K1"], "label": "有条件",
     "condition": "若厂商文档对 2026.10 版仍成立", "evidence": ["E7"]}
  ],
  "options": [
    {"id": "甲", "hard_constraints_ok": true, "failed_constraints": [], "necessary": ["K1", "K3"]},
    {"id": "乙", "hard_constraints_ok": false, "failed_constraints": ["要买新服务器，超出预算"], "necessary": ["K1"]}
  ],
  "chosen": "甲",
  "status": "只能条件式推荐",
  "must_fix": [{"id": "M1", "kind": "事实", "text": "删除已推翻的 K6 说法", "evidence": ["E12"]}],
  "objections": [{"target": "E9", "issue": "摘录只覆盖 Linux，台账按全平台计", "affects": ["K3"]}]
}
```

- `support` 取 强 / 中 / 弱 / 仅C / 无。`counter` 取 无 / 弱于支持 / 相当 / 强于支持。`label` 是裁判自己判出的标签，脚本会按判定表重算，并列出两者不一致的地方。
- `options` 必须逐一列出材料里的全部方案，`chosen` 必须是其中之一；每个方案 `necessary` 里的 K#、每条主张 `premises` 里的 K#，都必须在 `claims` 里给出判定，前提不能成环。不满足时 `accept` 判为格式不合格，可以重试。
- `must_fix` 每项要有 `kind`（事实 / 设计）和 `text`；事实修正的 `evidence` 是冻结 E# 字符串列表。`objections.affects` 只引用冻结 K#；`target` 是字符串，可用台账描述标签，涉及 K#/E# 时必须在冻结台账内。`objections` 每项要有 `issue`、`affects`（K# 列表）和 `impact`："改变判定"（异议成立时判定或推荐会变）或"仅记录"（只是台账记法要改）。没写 `impact` 按"改变判定"处理；只有"改变判定"、且涉及被选方案必要事实的异议才要求退回。非产出型问题，`must_fix` 写空列表。没有异议时，`objections` 写空列表。
- `check` 会按当前 judge.md 重新计算档位，并与 `verify/verdict.json` 比对；两者不一致（文件被改或过期）记 FAIL。

## 7. log.md

`debate.py init` 生成三节：`## 配置`、`## 匿名映射`、`## 事件记录`。脚本按时间顺序在事件记录里追加：

```
- [阶段] R0 验收 | 完成 | 2026-10-27 10:12 | r0/A.md r0/B.md r0/C.md
- [派发] R0 A 第1次 | 请求 anthropic/claude-sonnet-5-5 | 回执 anthropic/claude-sonnet-5-5 | runId … | 卡死保护 1800 秒
- [验收] R0-A 第1次 | 通过
- [故障] R0-B 第1次 | 中断（回执 ok，文件未收尾）| 已重试
```

阶段状态只能是：完成、跳过（写原因）、降级（写原因）、失败（写原因）；进行中和准备不算终态。必需阶段（P0、R0 验收、V 核验、分诊、每个开过的轮次的验收与核验、裁决、产出型的合并与终稿复查、交付）记为跳过或降级时，`check` 记为降级；P0、R0 验收、裁决、交付失败记为阻断。主持需要补充说明时，用 `debate.py note` 追加。

摘录核对：`debate.py quotes` 把每份证据文件的哈希记进 run.json；`check` 要求每份已验收的证据文件都被核对过，而且核对之后没被改动。

## 8. final.md 固定标题

依次是：
- `## 直接回答`：不超过 150 字，写答案、适用条件和下一步，不出现 K#/E# 编号。
- `## 状态`：三档之一，不得高于 `verify/verdict.json` 里的 `status_max`。
- `## 流程完整度`：完整 / 降级：原因与影响 / 未完成：原因。
- `## 结论与理由`
- `## 关键依据`
- `## 重要分歧与少数意见`
- `## 仍未核验的前提`：有才写。
- `## 改判条件`
- `## 设计选择清单`
- `## 自测方案`：决策题和技术设计题在有证据空缺时写。
- `## 审计附录`：由 `debate.py audit <run> --write` 生成。

直接回答、状态、流程完整度、结论与理由、关键依据、改判条件这几节必须有内容。术语第一次出现时用一句话解释。K#/E# 编号表和来源家族放在审计附录或关键依据里，不放进直接回答。

## 9. v10.3 资料与裁决闭合

`material-scope <场次> local-complete|open-current|mixed-incomplete --reason … [--gaps …]` 在派发前写 run.json.material_scope；mixed-incomplete 的 gaps 必填。未登记的历史场次按旧外部检索要求检查，不回写历史。

judge_input.coverage 逐 K 记录支持/关键反对证据、已覆盖证据和缺项。快照须包含原始链接、定位摘录、内容和材料指纹；源内容/版本由现有缓存索引哈希与整包指纹记录。`--sources E#=本机文件` 可附复现包（冻结代码、输入、执行命令、输出），文件所在目录要用 `--allow-root` 授权，台账 E 行的 `摘录 "…"` 必须能在包内定位。机械定位不能证明语义支持，主持与独立核验员仍须复核上下文和复算。

claims.id、premises、options.necessary 必须存在于当次 judge-input/ledger.md 的主张台账；claims.evidence 必须存在于证据台账。缺材料不表示事实为假，但对应高关键事实不会得到支持推荐的标签。台账遗漏写异议，核验后重生成材料。单一来源复用和设计/偏好均不误判为缺快照。

JUDGE 首次任务保存工作骨架及指纹，每节保存；完整标记和结论数据校验通过才验收。没完成时改了材料，用 `task JUDGE --retry` 再派，脚本会开新的一代、从头裁决。已验收裁决的新材料用 --return/--redo，不能直接沿用旧 verdict。
