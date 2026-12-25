# OpenClaw：接入共享核心

这是与 Hermes、通用 CLI/MCP 共用的运行方式。**一次性接入，后续只需更新核心**。同一受信 Linux 用户需要 Python 3.11+、用户级 systemd、bubblewrap 和已登录的官方模型 CLI，见[模型与费用边界](../hermes/README.md)。不读取 OpenClaw 的模型凭据，也不把其他 Agent 的消息/历史交给席位。

1. 从已核实来源取得整仓。在仓库根目录运行 `python3 -IB manage.py update`（如果 Hermes 已安装过同版可仅运行 `python3 -IB manage.py status`）。
2. 把 OpenClaw 的专用 `roundtable` Agent 工作区设为 **`hosts/openclaw/`** 的绝对路径，保持整个仓库可读，不要单独复制这三个文件。新会话的键应以 `agent:roundtable:` 开头。工作区必须允许调用本机 Python 和访问本人共享安装。若宿主隔离策略不允许，不要关闭它来绕过限制。
3. 先用下面的本机演示确认只产生提案。真正交谈时由适配器使用当前会话键，不要复用示例键。

```sh
cd hosts/openclaw
python3 -IB entry.py --session-key agent:roundtable:example list
printf '%s' '比较两种可重复使用的包材' | python3 -IB entry.py --session-key agent:roundtable:example plan --mode lite
```

原生入口仍在仓库根目录 `AGENTS.md`。**已有工作区不会被自动改写**。如选择迁移，先处理完旧场次，备份用户配置，在宿主中切换专用工作区。原 `sessions_spawn`、旧话题控件、Lite 追加表态、自动检索 Pro 及旧存档仍属于原生路径；它们不会因执行 `manage.py update` 被静默替换。共享入口用统一的模型执行器、同一份判定规则和审批流程；对话里的型号和轮次需明确提供，Pro 是冻结材料评审。要回原生模式，将工作区切回原目录即可。
