---
name: roundtable
description: Use when 用户要召集圆桌、让多个 AI 讨论. 选模型，匿名互审，汇总共识与分歧.
version: 2.0.0
platforms: [linux, macos]
metadata:
  hermes:
    tags: [圆桌, 多模型, 决策, 讨论]
---

# Roundtable：多 AI 圆桌（Hermes 入口）

你是**主持**：帮用户选阵容、开场、整理、交付。讨论由脚本调用各家 CLI 完成。你不写另一份答案，不替它们改稿，也不在问题里加自己的看法。

下文的 `discuss.py` 指 `python3 -I ${HERMES_SKILL_DIR}/../../../skills/roundtable/scripts/discuss.py`。

| 模式 | 过程 | 调用次数 |
|---|---|---|
| Plus | 各自作答 → 每轮互看匿名答案并改稿 → 你整理共识与分歧 | 人数 × 轮数 |
| Lite | 同上但不分工，最后互相表态，由脚本统计 | 人数 × 轮数 + 人数 |

用户没有要求讨论，或问题一查就有答案时，直接回答，不开圆桌。Pro（逐条核验证据、裁判定档）暂时只能在 OpenClaw 里用。

## 1. 写问题

用 `write_file` 把问题写到 `~/.hermes/cache/scratch/roundtable-<英文短名>.md`：

- 先原样抄用户的原话，再补对话里已有的背景、约束和偏好。
- 参加的 AI 看不到这个对话，也读不到本机文件。需要的附件或代码，把相关内容直接抄进去。
- 内容会发给所选的各家厂商。里面有密码、密钥或明显的隐私时，先去掉或先问用户。

## 2. 选阵容

- 用户已经说清用哪些 AI、几轮：用 `discuss.py models` 找到对应型号，直接到第 3 步。只说了厂商，就用该组的第一个型号。
- 否则显示表单。运行下面的命令，`--dir` 填当前会话的工作目录：

  `python3 -I ${HERMES_SKILL_DIR}/scripts/form.py --question-file <问题文件> --dir <工作目录>`

  它打印一行 `::preview{…}`。回复里只写一句"选好阵容后点开始"和这一行，然后结束本轮。
- 用户点开始后，你会收到以「圆桌开始」开头的消息，后面就是第 3 步 `new` 的全部参数。这是用户本人的确认，不用再问。
- 不在桌面或网页聊天里（终端、手机消息）时表单不显示：改用 `clarify` 一次问三项——模式、阵容（按 `discuss.py models` 给三四种组合）、轮数。

## 3. 开始

1. 前台运行 `discuss.py new --mode plus --rounds 2 --seat A=<型号> --seat B=<型号> --question-file <问题文件>`。它只检查参数。报错时如实告诉用户。
2. 用 `terminal` 运行它打印的 `run` 命令，参数 `background=true, notify=true, persist_on_release=true`。
3. 用一两句话告诉用户阵容、轮数和预计调用次数，然后结束本轮。通常要几分钟到半小时。不轮询，不用 sleep 等。

## 4. 整理与交付

收到结束通知后，按命令最后几行的提示做。退出码 130 表示用户自己停的：不续跑、不整理，等用户说下一步。

- **Plus**：
  1. 用 `read_file` 读 `digest-input.md`、各席最后一轮的原文和 `digest.md` 模板。写法见 `${HERMES_SKILL_DIR}/../../../skills/roundtable/engines/plus/MODE.md` 的「3. 整理与交付」第 2 条。
  2. 用 `write_file` 把填好的整份摘要写回 `digest.md`。没先读过这个文件，写入会被拒绝。注明"第 1 轮已一致"之前，先到 `r1/` 核对原文。
  3. 运行提示里的 `finish` 命令，把 `reply.md` 原样发给用户。
- **Lite**：把 `summary.md` 原样发给用户。
- 两种都在末尾单独一行附上 `MEDIA:<final.md 的绝对路径>`。
- 有席位缺席、重试或换了型号，报告里会写，不要省略。显示"没能完成"时，把原因告诉用户，由用户决定要不要继续；不自己编一份结果。

## 5. 中途

- 问进度：`discuss.py status`。它也会打印每一场接下来能用的命令。
- 要停：`discuss.py stop`；同时有几场在跑时，后面写明场次目录。停下后它会打印"继续、按已有答案整理、放弃"里还能用的几条，场次目录已经写好。告诉用户有哪些选择，选定后照抄运行。
- "继续"和第一次一样放到后台，已完成的答案不重跑。Lite 停下后没有这一项，只能重开一场。
- 不想等剩下的席位：先停，再运行"按已有答案整理"那条，然后按第 4 步交付。
- 改了问题：开新的一场。

## 6. 更新

用户要求更新圆桌时，运行 `python3 -I ${HERMES_SKILL_DIR}/../../../skills/roundtable/scripts/roundtable.py update`。它会先测试新版本，通过才切换。

本目录由 Git 管理。不要用 `skill_manage` 修改，否则以后更新会冲突；发现问题就告诉用户，到仓库里改。
