# 版本记录

## v1.0.0（2026-10-29）：Lite / Plus / Pro 合并为一个技能

- 三个独立入口合并为一个 `roundtable` 技能和智能体；输入框上方选择模式（Lite / Plus / Pro），没选时用 `settings.json` 的 `default_mode`（Plus）。
- 参加讨论的模型 2–6 个（席位 A–F），总轮数 1–5；Pro 可选裁判与终稿复查。设置按话题保存，开场时冻结进场次记录。
- 话题设置升级为 schema 2（模式、A–F、轮数、roles），三种模式共用一份 `scripts/topic_selection.py`；`roundtable.py route` 统一分流，`test`/`release` 统一测试与打包。
- 引擎版本：Lite 1.3、Plus 1.3、Pro 10.6。
