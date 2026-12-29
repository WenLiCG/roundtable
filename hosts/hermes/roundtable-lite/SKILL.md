---
name: roundtable-lite
description: 快速圆桌：不分工，答完互相表态，由脚本统计. Use when 用户输入 /roundtable-lite.
version: 1.0.0
platforms: [linux, macos]
metadata:
  hermes:
    tags: [圆桌, 多模型]
    related_skills: [roundtable]
---

# /roundtable-lite

模式固定为 Lite。命令后面的话是问题，随消息附上的文件和长文本是材料。没写问题时，先问用户要讨论什么。

用 `skill_view` 读 `roundtable`，照它做，只有一处不同：运行 `discuss.py new` 和 `form.py` 时都加上 `--mode lite`，不再让用户选模式。
