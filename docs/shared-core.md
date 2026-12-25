# Roundtable Core · 本机协议 1

**一次安装、多宿主共用。** 适用同一受信 Linux 用户。各机器要分别从同一已核实的版本升级；不跨主机同步、不运行公网服务。其他系统或未授权的多租户不应直接使用这个执行环境。

## 谁负责什么

| 层 | 实现 | 责任 |
|---|---|---|
| 宿主 | `hosts/{openclaw,hermes,generic}/entry.py` | 取得本地会话身份，选择交互方式；不改判定规则 |
| 本地桥接 | `hosts/bridge.py` | 解析命令、按场次选版本，在全新解释器中只导入已校验的版本 |
| 核心 | `core/controller.py`、`core/engines.py`、`core/evidence.py` | 计划、预算、授权、消息构造、回执、验收、恢复、裁决、报告 |
| 共用规则与模板 | `skills/roundtable/scripts/`、`skills/roundtable/engines/` | 复用原有 Lite 模板和解析器、Plus 的任务/验收/拼装、Pro 判定表和方案分档，不为每个宿主再复制实现 |
| 执行器 | `providers/` | 用官方 Codex、Claude Code、Antigravity CLI 调用已选型号，校验运行身份，处理超时及取消 |
| 主持人 | 发起讨论的会话 | 根据已有稿件整理摘要，明确外发范围、复查结论和剩余不确定性 |

共享版的三种模式与审核边界对所有新适配器一致。Lite 默认两席一轮，不以投票认定事实；Plus 默认三席两轮；Pro 在 Plus 基础上再做三次独立上下文的材料核验、裁判和复查。Pro 的原文定位只证明引文出现，不保证资料真伪。要检索时先由主持在获准后收集，再把准备外发的材料整体交给本人核对。共享 OpenClaw 工作区不额外调用 `sessions_spawn`。原生版及旧存档保持兼容，但不受共享管理器调度，不能把两条工作流混用。

## Pro 如何处理作者和引用

核心根据已验收的任务确定作者，不接受模型自填的作者或映射。核验、裁判和复查使用同一套匿名编号。`options` 的键是匿名作者，值是按原模板提取的终稿正文。匿名化不替换正文中的字词，例如“席位 A 表示靠窗”和“答案 B 正确”保持原样。原始回执另存；提取终稿时沿用 Plus 的分节、换行和去除过程小节、结束标记规则。

只有修订稿 `## 对其他答案的意见` 中的三栏行才表示引用，例如 `答案B｜指出问题｜样品数量不够`。第一栏是上一轮另一份答案的编号，关系限于 `同意`、`指出问题`、`补充`。可用 `｜` 或 `|`；理由中的分隔符保留。普通过程笔记不推断为引用。自引、越界、缺列、未知关系或空理由均阻止转交。

评审输入的 `references` 以同一匿名作者为键，列出最后一轮对上一轮的意见。假设作者映射为乙、目标映射为甲，第二轮的上述引用变为：

```json
{"乙":[{"target":"甲","target_round":1,"relation":"指出问题","reason":"样品数量不够"}],"甲":[]}
```

这些意见不作为事实来源或终稿投票。独立首轮没有互评，列表为空。常见的厂商、型号、席位自报或内部路径会触发拦截，而不是改稿。身份检查不是脱敏保证，引用、写作风格和用户提供的材料仍可能暴露信息；不要授权发送敏感内容。身份映射在完成复查后才写入交付审查记录。

## 更新和恢复

在一个全新、可信的仓库检出上运行 [管理器](releases.md)。默认库目录是 `~/.local/share/roundtable`，安装时按内容指纹生成版本，不引用开发目录。`current` 只服务新提案；`plan` 返回 `id`、`protocol`、`core_version`、`release` 和 `version`（包括本场策略的程序指纹）。相同版本号不是相同内容的保证。`show`、`start`、`resume`、`finish` 等按场次的 `release` 定位旧版本。`list` 用当前版本读摘要。若旧版丢失、校验失败或协议不兼容，必须恢复相同的受信版本，不能自动换版重发。升级和回滚均不自动删除旧代码、不迁移场次。宿主 ABI 或用户界面变更需要单独更新适配器；协议 1 的管理器不激活其他协议。

场次保存在 `~/.local/state/roundtable/`，以私有目录和宿主身份摘要分隔。不同宿主共享厂商忙锁，不共享会话索引。相同用户下的程序可访问本地文件，这不是防恶意宿主的权限边界。执行器使用该 Unix 所有者已登录的官方 CLI，而不是读取聊天宿主的密钥；不允许相互不信任的用户共用此账户。账号级 DevLab 忙闲保护是只读的，启用或关闭会改变策略指纹。开始前查看[订阅、限制与审批](../hosts/hermes/README.md)。不要把 `--client`、确认码或 MCP 名称当密码。日志和报告含原稿，按私人材料保护，不能进 Git。

### 接入新宿主

首选每次调用独立运行 `python3 -IB hosts/generic/entry.py --client my-agent ...`，将问题作为 stdin 数据而不是 shell 字符串。也可以用 [本地 MCP](../hosts/generic/MCP.md) 生成和查询计划。批准仅在用户对**这一场**明确确认问题、完整外发范围、预算、确认码和已关闭额外消费后，由可信主持通过 CLI 操作。没有对应授权的宿主只能建场与查看。`uncertain` 表示可能已经消耗额度，绝不自动重放。终态后取回报告不重跑。

### Python SDK 和新执行器

从固定版本的工程根导入。下例只建场，不启动调用：

```python
from pathlib import Path
from core import Controller

api = Controller(Path.home()/'.local/state/roundtable', ['my-host', 'private-id'])
proposal = api.handle({'op': 'plan', 'question': '比较两种包装材料', 'mode': 'lite'})
print(proposal['summary'])
```

需要跨升级、后台执行的集成请使用上述 CLI（它完成版本解析）。直接嵌入 Python 时固定进程版本和数据目录，自定义目录须注入 `executor` 同步执行。不要让任意客户端提供可执行文件、模型地址或派发函数。`core.protocol.Task` 包含 run_id、task_id、model、prompt、timeout、attempt、protocol；可信执行器按 `execute(task, *, cancelled)` 返回同轮同次 `Receipt`，其中 `model` 必须来自实际回执、`id` 是真实执行标识。发生不明错误或不匹配即停止，不能以请求型号冒充回执。新执行器接入要同时定义可用路由、型号身份依据、隔离和费用边界，不允许默认 API 付费回退。

## 开发验收

在独立检出中、临时 HOME 和禁外网环境里运行。例子使用 Python 3.11+，不需要发起推理：

```sh
python3 -IB core/runtime.py self-test
python3 -IB skills/roundtable/scripts/roundtable.py test
python3 -IB -m unittest discover -s tests
python3 -IB -m unittest discover -s hosts/generic/tests
python3 -IB -m unittest discover -s hosts/hermes/tests
node --test hosts/hermes/tests/test_desktop.mjs
```

在 Hermes 自带的 Python 环境复跑最后一组 Python 测试以覆盖 FastAPI。`tests/test_shared.py` 只在隔离副本中更改核心默认轮数，检查各宿主新场、旧场、回滚、缺失版本和跨宿主读取限制。测试里的替身不能证明订阅可用、OpenClaw 已登录或 Desktop 已加载。管理器激活时仅做本地自检，不代替发布前全套回归、来源审查或宿主实机验证。
