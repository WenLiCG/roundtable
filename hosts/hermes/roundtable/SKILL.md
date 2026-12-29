---
name: roundtable
description: Use when 用户要召集圆桌、让多个 AI 讨论. 选模型，匿名互审，汇总共识与分歧.
version: 2.2.0
platforms: [linux, macos]
metadata:
  hermes:
    tags: [圆桌, 多模型, 决策, 讨论]
    related_skills: [roundtable-lite, roundtable-plus, roundtable-pro]
---

# Roundtable：多 AI 圆桌（Hermes 入口）

你是**主持**：帮用户选阵容、开场、整理、交付。讨论由脚本调用各家 CLI 完成。你不写另一份答案，不替它们改稿，也不在问题里加自己的看法。

下文的 `discuss.py` 指 `python3 -I ${HERMES_SKILL_DIR}/../../../skills/roundtable/scripts/discuss.py`。

| 模式 | 过程 | 调用次数（3 人 3 轮） |
|---|---|---|
| Lite | 各自作答 → 互看匿名答案并改稿 → 互相表态，由脚本统计 | 12 |
| Plus | 同上，但按角色分工，最后由你整理共识与分歧 | 9 |
| Pro | 各自作答并写明出处 → 你逐条核对原文 → 有争议再辩论 → 裁判按证据下结论，标明可信程度 | 6–12，另加你自己的用量 |

用户没有要求讨论，或问题一查就有答案时，直接回答，不开圆桌。

## 1. 写问题

用 `write_file` 把问题写到 `~/.hermes/cache/scratch/roundtable-<英文短名>.md`，每场用一个新的名字：

- 先原样抄用户的原话，去掉“开个圆桌”“这次用 2 轮”这类安排讨论的话，再补对话里已有的背景、约束和偏好。
- 参加的 AI 看不到这个对话，也读不到本机文件。

用户给的文件、长文本和代码是**材料**，不用抄进问题，第 3 步用 `--material <文件>` 交给脚本，原文会附给每一位：

- 随消息附上的文件，直接用它的路径。只写在消息里的长文本，先存成一个文件。
- 只收文本文件，合计最多 10 万字。PDF、Word 用 `read_file` 取出文字，存成 `.md`；图片写成文字说明。太长时挑出相关部分，并告诉用户你挑了哪些。

问题和材料会发给所选的各家厂商。里面有密码、密钥或明显的隐私时，先去掉或先问用户。

## 2. 选阵容

先运行 `discuss.py config`，看用户在左侧「圆桌」页保存的模式、轮数和每个角色用的 AI。

- **有保存的设置**：直接到第 3 步，不再问，也不显示表单。用户这次另外说了轮数、模式或 AI，就只在第 3 步写那几项。
- **没有保存，但用户已经说清用哪些 AI、几轮**：也直接到第 3 步。
- **其他情况，或者用户想重新选**：显示表单。运行下面的命令，`--dir` 填当前会话的工作目录；有材料、或用户已经指定模式时，加上 `--material <文件>`、`--mode <模式>`：

  `python3 -I ${HERMES_SKILL_DIR}/scripts/form.py --question-file <问题文件> --dir <工作目录>`

  它打印一行 `::preview{…}`。回复里只写一句"选好阵容后点开始"和这一行，然后结束本轮。
- 用户点开始后，你会收到以「圆桌开始」开头的消息，后面就是第 3 步 `new` 的参数。这是用户本人的确认，不用再问。
- 不在桌面或网页聊天里（终端、手机消息）时表单不显示：改用 `clarify` 一次问三项——模式、阵容（按 `discuss.py models` 给三四种组合）、轮数。

用户点名用哪些 AI 时，型号这样定：说了具体型号，用 `discuss.py models` 找到对应的写法；只说了厂商，先用保存的设置里这一家的型号，没有再用 `models` 里该组的第一个。

用户要改以后的默认设置（例如“以后都用 3 轮”“默认加上 Grok”“裁判换成 GPT”）：运行 `discuss.py config --rounds 3`，模式、轮数和 AI 的写法和 `new` 相同，只写要改的；增减或更换讨论者时，要用 `--seat` 写全整组；Pro 的裁判是 `--judge`，终稿复查是 `--review`，没单独设过复查时，它跟着裁判一起换；写成空的（`--judge ""`）就改回自动。改完把它打印的结果告诉用户。用户没说“以后”或“默认”，就只用于这一场，不保存。

## 3. 开始

前台运行 `discuss.py new --question-file <问题文件>`，有材料就加 `--material <文件>`，每个文件写一次。它只检查参数，不调用模型。报错时如实告诉用户。

- 不写别的参数，就用保存的设置。这一场要改的才写：`--mode plus`、`--rounds 3`；换 AI 时写全整组 `--seat A=<型号> --seat B=<型号>`。
- 没有保存的设置时，这三项都要写。Plus 和 Pro 的席位字母就是角色：A 建构、B 找错、C 替代与量化、D 落地、E 风险审查、F 使用者视角。
- Plus 只对明确写给每位的独立限字行（如“每位完整回答不超过 300 字”）做自动计数核对。超出时照实标注，保留原文，不另请模型压缩。
- Pro 再加 `--type`：事实核查、决策、技术设计、预测，选最接近的一个。用户要的是一份成品（文稿、方案、代码）时加 `--deliverable`；只分析所给的材料时加 `--offline`（不查网页，仍会把材料发给选定的模型）。轮数是上限，证据够了会提前裁决；用户说“固定几轮”才加 `--fixed`。

**Lite 和 Plus**：用 `terminal` 运行它打印的 `run` 命令，参数 `background=true, notify=true, persist_on_release=true`。用一两句话告诉用户阵容、轮数和预计调用次数，然后结束本轮。通常要几分钟到半小时。不轮询，不用 sleep 等。

**Pro**：告诉用户阵容、裁判和预计调用次数。裁判和某位讨论者同一家时提醒一句：选中那一家的方案时，可信程度可能被压低。然后按第 5 步做。

## 4. Lite 和 Plus：整理与交付

收到结束通知后，按命令最后几行的提示做。退出码 130 表示用户自己停的，等用户说下一步。

- **Plus**：
  1. 用 `read_file` 读 `digest-input.md`、各席最后一轮的原文和 `digest.md` 模板。写法见 `${HERMES_SKILL_DIR}/../../../skills/roundtable/engines/plus/MODE.md` 的「3. 整理与交付」第 2 条。
  2. 用 `write_file` 把填好的整份摘要写回 `digest.md`。没先读过这个文件，写入会被拒绝。注明"第 1 轮已一致"之前，先到 `r1/` 核对原文。
  3. 运行提示里的 `finish` 命令，把 `reply.md` 原样发给用户。
- **Lite**：把 `summary.md` 原样发给用户。
- 两种都在末尾单独一行附上 `MEDIA:<final.md 的绝对路径>`。
- 有席位缺席、重试或换了型号，报告里会写，不要省略。命令以“错误：”结束时，把原因告诉用户，由用户决定下一步；不自己编一份结果。

## 5. Pro：一批一批地做

下文的 `debate.py` 指 `python3 -I ${HERMES_SKILL_DIR}/../../../skills/roundtable/engines/pro/scripts/debate.py`。动手前先读这些，后面都按它们做：

- `${HERMES_SKILL_DIR}/../../../skills/roundtable/engines/pro/references/scripted.md`：在 Hermes 里怎么派发，哪些步骤脚本已经代劳。和 MODE.md 不一致时，以它为准。
- `${HERMES_SKILL_DIR}/../../../skills/roundtable/engines/pro/MODE.md`：第 3 节的 3.1、3.3–3.7，流程和判断标准。
- `${HERMES_SKILL_DIR}/../../../skills/roundtable/engines/pro/references/formats.md`：第 5 节（台账）和第 8 节（final.md）的格式。
- `${HERMES_SKILL_DIR}/../../../skills/roundtable/engines/pro/references/decision-tables.md`：第 1–3 节，怎么定证据等级。

顺序是：填好问题包 → `batch … R0` → 核对证据、写台账、分诊 → 需要时核验或再辩一轮 → 生成裁判材料 → `batch … JUDGE` → 成品类还要合并和复查 → 写 `final.md`、自检、交付。整轮、核验、裁判和复查通过后，命令会打印下一步。

- 每个 `batch` 都用 `terminal` 放到后台，参数和第 3 步的 `run` 相同。用一句话告诉用户在等什么，然后结束本轮；收到结束通知就接着做下一步，不用等用户催。
- 证据要你自己打开原文核对，不能只看脚本的 ✓。台账、分诊理由和报告都由你写，但不加自己的答案，也不投票。
- `debate.py check` 有 FAIL 时先修；修不了，就按"未完成"交付并写明原因。
- 交付时先说结论、可信程度、重要分歧和什么情况下结论会变，再单独一行附上 `MEDIA:<final.md 的绝对路径>`；成品在 `deliverable/` 里，也一并附上。

## 6. 中途

- 问进度：`discuss.py status`，列出最近三场和正在跑的；更早的在后面写明场次目录。
- 要停：`discuss.py stop`；同时有几场在跑时，后面写明场次目录。收到的答案都已保存。
- 要接着做：再运行同一条 `run` 或 `batch` 命令，和第一次一样放到后台。已完成的答案不重跑。Plus 里已经缺席的不再试；全员都没完成时，重新开一场。
- 不想再等某一席：先停，再接着做，把它记为缺席。
  - Plus：运行 `python3 -I ${HERMES_SKILL_DIR}/../../../skills/roundtable/engines/plus/scripts/rt.py failed <场次> <第几轮> <席位> --reason "用户不等了"`，再运行 `run`。
  - Pro：用 `batch` 只跑这一轮的其余席位，例如 `batch <场次> R0-A R0-B`，没写进去的 C 就是缺席。
- 改了问题：开新的一场。

## 7. 更新

用户要求更新圆桌时，先用 `discuss.py status` 确认没有正在跑的讨论，再运行 `python3 -I ${HERMES_SKILL_DIR}/../../../skills/roundtable/scripts/roundtable.py update`。它会先测试新版本，通过才切换。

本目录由 Git 管理。不要用 `skill_manage` 修改，否则以后更新会冲突；发现问题就告诉用户，到仓库里改。
