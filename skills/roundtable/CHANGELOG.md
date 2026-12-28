# 版本记录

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
