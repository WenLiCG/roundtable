# Roundtable · 多 AI 圆桌讨论

让 2–6 个 AI 先各自作答，再匿名互看、改稿，共 1–5 轮，最后给出共识、分歧和每一份完整答案；要求更严时，逐条核对出处，由裁判按证据下结论。默认中文交付。

讨论逻辑只有一份，不同的 agent 共用：

| | Lite | Plus | Pro |
|---|---|---|---|
| **Hermes** | 可用，已用真实模型跑通 | 可用，已用真实模型跑通 | 可用，已用真实模型跑通 |
| **OpenClaw** | 可用，1.1.0 以后的改动未在真机上测试 | 同左 | 同左 |

## 三种模式

| 模式 | 过程 | 适合 |
|---|---|---|
| Lite | 各自作答 → 互看匿名答案改稿 → 互相表态，由脚本统计共识 | 快速收集多个角度 |
| Plus | 各席分工作答 → 匿名互审改稿 → 主持的 AI 整理共识与分歧，不另写答案 | 一般的方案讨论 |
| Pro | 各自作答并写明出处 → 主持的 AI 逐条核对原文 → 有争议再辩论 → 匿名裁判按证据下结论，标明可信程度；要成品时再合并、复查 | 需要逐条查证的重要判断，最慢 |

多个模型意见一致，不等于事实正确。

## 在 Hermes 里使用

需要 Python 3.10 以上，以及至少两个已登录的命令行工具：`codex`（GPT）、`claude`（Claude）、`agy`（Gemini）。

```bash
git clone https://github.com/WenLiCG/roundtable.git ~/.local/share/roundtable
cd ~/.local/share/roundtable
python3 -I skills/roundtable/scripts/roundtable.py test      # 离线测试，约半分钟
python3 -I skills/roundtable/scripts/discuss.py models       # 看本机有哪些型号可用
hermes config set skills.external_dirs '["~/.local/share/roundtable/hosts/hermes"]'

# 设置页
mkdir -p ~/.hermes/plugins ~/.hermes/desktop-plugins
ln -sfn ~/.local/share/roundtable/hosts/hermes/plugin ~/.hermes/plugins/roundtable-settings
ln -sfn ~/.local/share/roundtable/hosts/hermes/plugin/ui ~/.hermes/desktop-plugins/roundtable-settings
hermes plugins enable roundtable-settings
```

`hermes config set` 会替换原有的 `external_dirs`；已经配置过别的目录时，要一起写进去。

**选 AI 和轮数：** 刷新 Hermes 网页（不用重启），左侧会多一个「圆桌」。在那里选模式、轮数和每个角色用的 AI，讨论者可以增减，2–6 位；Pro 还可以选裁判和终稿复查。保存后一直有效，保存本身不调用模型。

**开始讨论：** 在默认的 Hermes 里输入命令，后面直接写问题，需要时附上材料（文件，或粘贴的长文本）：

| 命令 | 用哪种模式 |
|---|---|
| `/roundtable 你的问题` | 设置页里保存的模式 |
| `/roundtable-lite 你的问题` | Lite |
| `/roundtable-plus 你的问题` | Plus |
| `/roundtable-pro 你的问题` | Pro |

也可以直接说“开个圆桌，问题是……”。保存过设置就直接开始；没保存过，聊天里会出现一张表单，选好再点“开始讨论”。只想改这一场，就在话里说明，比如“这次用 3 轮”。讨论在后台进行，结束后 Hermes 会发来摘要和完整报告。

材料只收文本，合计最多 10 万字；PDF、Word 由 Hermes 先取出文字。每位讨论者都会看到原文，报告里只列文件名。

**Pro 要知道的几点：**

- 每一批跑完，聊天里的 Hermes 都要接着核对证据、写台账、决定下一步，所以它自己也会用掉不少额度。3 位讨论者、最多 3 轮，讨论部分约 6–12 次调用，裁判退回重判、格式不合格重试另计。
- 轮数是上限，证据够了会提前裁决。想跑满，就说“固定 3 轮”。
- 没指定裁判时，优先选没参加讨论的厂商。
- 要一份成品（文稿、方案）时直接说，Pro 会合并草稿，再请另一个 AI 复查。

设置页在 Hermes 网页版里测过，原生桌面端还没有测。

- **额度：** 用的是各命令行自己的订阅登录。脚本会去掉环境里的 API 密钥，避免变成按量计费。套餐用完后会不会继续扣费，取决于你在各家账号里的设置；Gemini 这一席已关掉套餐外的付费点数。想少用额度就选小型号：GPT-6 Luna、Claude Haiku 4.5、Gemini Hydrogen low 都跑通过 Pro。
- **权限：** 席位只能联网查证，不能读本机文件、运行命令或使用连接器。2026-12-27 用 codex 0.179、Claude Code 2.1.358、agy 1.6.1 实测过。
- **网页原文：** Gemini 和 Grok 只能搜索，不能打开网页；Claude 能打开，但它的工具只给转述。Lite 和 Plus 里，前两家引用的网页大多会标“未核实”；Pro 里由脚本取回原文，再附给这三家。有些网站（例如知乎、Stack Overflow）会拒绝脚本，那就只能算未核实。
- **Grok 等 Hermes 里登录的模型** 也能选。Grok 4.6 真实调用过，其他的还没试过。
- **报告里的“实际型号”**：Claude 和 Hermes 写的是真正作答的型号。Codex 只在中途换型号时才说明，没有说明就按请求的型号记录。Gemini 的命令行不报告作答型号，写的是请求的型号；型号不可用时它会报错。

## 在 OpenClaw 里使用

首次安装、从 1.0.0 更新、还没测过的内容和验收清单，都在 [docs/openclaw.md](docs/openclaw.md)。

## 设置

默认阵容和轮数写在 `lite/settings.json`、`plus/settings.json`、`pro/team-settings.json` 和根目录的 `settings.json`。**不要直接改这些文件**，否则以后更新会冲突。在同一目录新建 `<名字>.local.json`，只写要改的项：

```json
{"seats": {"A": "anthropic/claude-sonnet-5-5", "B": "openai/gpt-6.1-sol"}, "rounds": 2}
```

`seats` 会整组替换，其他项逐项覆盖。这些文件不进 Git。

Hermes 不用上面这些阵容，它用「圆桌」页保存的设置。那份设置在根目录 `settings.local.json` 的 `discuss` 里，也可以用命令查看和修改：`discuss.py config`、`discuss.py config --rounds 3`。

## 更新

每台机器运行一次：

```bash
python3 -I skills/roundtable/scripts/roundtable.py update
```

先等正在进行的讨论结束。它会把新版本放到旁边跑完全部测试，通过才切换；没通过就继续用原版本。加 `--branch 分支名` 可以切换分支。

讨论规则、模板和报告格式更新后，各个 agent 都会用上，不需要分别修改。

Hermes 里也不用重启，只有一个例外：这次更新改了设置页的后端 `hosts/hermes/plugin/dashboard/plugin_api.py`。这时要在网页左侧的 Hermes Market → Installed 里，把 `roundtable-settings` 关掉再打开，几秒后生效。

## 仓库结构

```text
skills/roundtable/
  engines/{lite,plus,pro}/   讨论规则、模板和测试，所有 agent 共用
  scripts/discuss.py         跑一场讨论：派发、重试、验收、停止、续跑
  scripts/pro.py             Pro 的派发：附上材料和网页原文，保存回复，做不需要判断的收尾
  scripts/seats/             怎么调用每种模型，一种一个小文件
  scripts/roundtable.py      OpenClaw 分流；测试、更新和打包
  SKILL.md                   OpenClaw 入口
hosts/hermes/                Hermes 入口：技能说明、三个直达命令、聊天里的表单、左侧的设置页
AGENTS.md                    OpenClaw 专用智能体的说明
lite/ plus/ pro/             默认设置；运行记录也在这里，不进 Git
docs/                        OpenClaw 更新说明、审查处理结果
```

**接入新的 agent：** 写一页说明，让它把问题存成文件，运行 `discuss.py new`，再运行 `discuss.py run`（Pro 是 `discuss.py batch`），按命令最后的提示整理和交付。参考 `hosts/hermes/roundtable/SKILL.md`。要做设置页，读写都用 `discuss.py config --json`，型号列表用 `discuss.py models --json`。

**接入新的模型：** 在 `scripts/seats/` 加一个文件，实现“输入提示词，返回正文和实际型号”，再登记到 `seats/__init__.py` 的 `ROUTES`。

## 隐私与安全

- 问题、材料和其他席位的答案会发给所选的各家厂商，不要在里面放密码或密钥。
- 讨论记录保存在本机的 `lite/runs/`、`plus/runs/`、`pro/debates/`，不进 Git。Antigravity 和 Hermes 还会在各自的目录里保留会话记录。
- OpenClaw 里成员的访问范围靠任务约定，不是强制隔离。
- 讨论结论不等于授权发布、部署、修改项目或付费。

## 许可

还没有指定开源许可证。公开可见不代表允许使用、修改或分发。
