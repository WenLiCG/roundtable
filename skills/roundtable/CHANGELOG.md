# 版本记录

## v1.2.1（2026-12-29）：修正复查、取证与改稿，减少重复读写

- Pro 开场表单选“自动”或“和裁判相同”时，本场不再沿用已保存的指定型号。只分析所给材料时，不抓取网页；本地引文仍可核对。
- Pro 保留原题里的 A方、B方等称呼，改稿席能看到自己的完整底稿和修订记录。复查只接受三种明确结论，避免把否定句判成可交付。裁判列出的硬约束失败项生效，重复的修正编号会被退回。
- Lite 保留漏写标题的正文，结束时只生成一次报告。Lite 和 Plus 按轮复用材料、答案和计数。
- Hermes 的 Plus 识别问题中单独一行的明确要求，如“每位完整回答不超过 300 字”。超出时标明实测字数，保留原稿，不追加模型调用。

## v1.2.0（2026-12-28）：Hermes 里也能用 Pro，三个直达命令

- Hermes 支持 Pro：新增 `discuss.py batch` 和 `scripts/pro.py`，一批一批地派发、验收、核对引文、计算档位；核验证据、写台账和写报告由主持做。规则仍是 Pro 引擎那一份。
- 新增 `/roundtable-lite`、`/roundtable-plus`、`/roundtable-pro`：后面直接接问题，可以附上材料。
- 三种模式都能带材料：`discuss.py new --material <文件>`，原文附给每一位讨论者，报告里只列名字。
- 设置页和开场表单增加 Pro、裁判和终稿复查。没指定裁判时，优先选没参加讨论的厂商。Claude 的型号列表加上 Haiku 4.5。
- 修正：Gemini 引用的网页是会过期的跳转链接，现在换成真实网址，三种模式都有效。
- Claude 的网页工具只给转述，引文多半对不上原文。Pro 里改成先由它找来源，脚本取回原文再附给它，和 Gemini、Grok 一样；各席都用自己的型号去找。
- 用小型号真实跑过两场 Pro（决策类 2 轮、成品类 1 轮），并按暴露的问题修正。OpenClaw 侧仍只做过离线测试，见 `docs/openclaw.md`。
- 精简：三种模式的席位调用、篇幅规则、“在不在跑”的判断各只剩一份；续跑统一成“再运行同一条命令”，去掉单独的收尾、取消和放弃流程；全部测试从约三分钟降到半分钟。
- 去掉：旧格式场次的支持；Plus 验收后再核对文件有没有被改过；`debate.py release` 和 `verify-release`，改用 `roundtable.py` 的同名命令；说明里没提到的几个选项。
- 引擎版本：Lite 1.4、Plus 1.4、Pro 10.8。

## v1.1.0（2026-12-27）：可以在 Hermes 里使用

- 新增 `scripts/discuss.py`：不依赖宿主，跑完一场 Lite 或 Plus，包括重试、停止、续跑和取消。Pro 暂不支持。
- 新增 `scripts/seats/`：直接调用 Codex、Claude Code、Antigravity、Hermes 和 OpenClaw，一种一个小文件。
- 新增 `hosts/hermes/`：Hermes 的技能说明、聊天里的开场表单，以及左侧的「圆桌」设置页（模式、轮数、每个角色用的 AI，讨论者可增减）。
- 新增 `discuss.py config`：保存默认的模式、轮数和阵容，`new` 没写明的就用它。
- 新增 `roundtable.py update`：新版本通过全部测试才切换。
- 本机设置写进 `*.local.json`，不进 Git，更新时不冲突。
- 发布前会检查三种模式里正在进行的场次。
- 处理了 1.0.0 的审查清单，见 `docs/review-1.0.0.md`。OpenClaw 侧的改动只做过离线测试，见 `docs/openclaw.md`。
- 引擎版本：Lite 1.4、Plus 1.4、Pro 10.7。

## v1.0.0（2026-10-29）：Lite / Plus / Pro 合并为一个技能

- 三个独立入口合并为一个 `roundtable` 技能和智能体；输入框上方选择模式（Lite / Plus / Pro），没选时用 `settings.json` 的 `default_mode`（Plus）。
- 参加讨论的模型 2–6 个（席位 A–F），总轮数 1–5；Pro 可选裁判与终稿复查。设置按话题保存，开场时冻结进场次记录。
- 话题设置升级为 schema 2（模式、A–F、轮数、roles），三种模式共用一份 `scripts/topic_selection.py`；`roundtable.py route` 统一分流，`test`/`release` 统一测试与打包。
- 引擎版本：Lite 1.3、Plus 1.3、Pro 10.6。
