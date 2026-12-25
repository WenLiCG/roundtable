# 在 Hermes Agent 中使用 Roundtable

这是共享核心的 Hermes 入口，不是 OpenClaw 模拟器。不会接管普通对话，不需要 `openclaw`、`sessions_spawn`、`chat.inject` 或 OpenClaw 控件。主持仍是当前 Hermes 会话。席位独立运行，**不会直接获得当前工作树的写权限**。

这是新安装流程，不必复制引擎。Hermes、[OpenClaw 共享入口](../openclaw/README.md)和[其他客户端](../generic/README.md)使用同一用户的 `~/.local/share/roundtable/current`。程序在建场时锁定版本和输入，升级或回滚只影响新场次。见[统一升级说明](../../docs/shared-core.md)。

## 安装前

使用可信的、单一所有者的 Linux 账户。需要 Python 3.11+、IANA 时区数据、用户级 systemd、bubblewrap、Hermes Agent（开发基线 v1.0.8）及所选厂商的官方 CLI 和订阅登录。桌面面板另需支持插件 REST 的 Hermes Desktop 与 Dashboard。同一 Unix 账户下的其他程序可读账户文件，勿把面板或具有终端权限的主持开放给不可信用户。

宿主路由 `codex/…`、`claude/…`、`agy/…` 分别指 OpenAI Codex、Anthropic Claude Code、Google Antigravity CLI，**不是** Hermes 主持的 provider 名称或 API key。`list` 会列出建议型号，不表示本机已授权或可用。选本机确有权限的完整型号；只装两家就明确选两席。模型缺失、身份无法核对、超时或疑似已发但无回执时不要自动改用别家。请先在账户中关闭额外消费、检查订阅及额度。程序无法替你核实账单；上限按席位 CLI 启动次数计，不是令牌、费用或底层 HTTP 请求数上限。

从仓库根目录执行（OpenClaw 的发布 zip 不含这个宿主）：

```sh
# 离线回归，不需要推理；Dashboard 用 Hermes 的 Python 环境另测
python3 -IB skills/roundtable/scripts/roundtable.py test
python3 -IB -m unittest discover -s hosts/hermes/tests
# 只打包到新目录，便于先检查；不写 Hermes 配置
python3 -IB hosts/hermes/install.py --stage "$HOME/roundtable-inspect"
# 正式安装到默认 ~/.hermes；--profile 可省略
python3 -IB hosts/hermes/install.py --install --profile
```

安装器拒绝覆盖已有同名目录。首次安装会创建共享版本；已有 `current` 时只校验它，不自动切换版本。`--stage` 生成独立检查包（内含测试专用版本库，检查场次留在包内 `stage-home/`，禁止启动和恢复席位），不能当作正式插件手工复制。先在 `~/.hermes/backups/roundtable-时间/` 备份默认配置，再安装独立的 `skills/roundtable`、`plugins/roundtable`、`desktop-plugins/roundtable`。插件不授予内置工具覆盖权限。可选新建 `roundtable` profile，不复制凭据，不改默认 profile 选择；主持沿用默认模型名，Hermes 的共享登录机制仍可能读取默认登录，关闭该主持的内置记忆和用户画像。不要把“独立 profile”当凭据隔离。

新会话用 `/roundtable 问题`，或从独立工作区启动：

```sh
cd "$HOME/.hermes/profiles/roundtable/workspace"
hermes -p roundtable chat
```

重新载入 Desktop 和提供 Dashboard REST 的进程后可使用面板。桌面历史和聊天历史分开；从本机桌面取回一场，用下面的 `--desktop` 前缀。部署不会自动重启正在服务其他对话的网关。已有可信 `~/.local/bin/devlab` 的单用户机器可给安装器追加 `--devlab-guard`，启用账户级保护，在所有共享入口的新派发前只读 `devlab status`，活动任务、相关冷却或状态不可用时暂停。它不是跨产品的原子锁，不注册项目、不修改 DevLab。

## 发起、等待、取回

```sh
rt() { python3 -IB "$HOME/.hermes/plugins/roundtable/entry.py" "$@"; }
rt list
printf '%s' '反复使用的样品包装选纸袋还是布袋？' | rt plan --mode lite
```

`plan` 不调用席位，返回冻结的 `run`（含 `id`、`code`、型号、材料、轮数和上限）及 `summary`。也可用 `rt plan --json < /私有目录/方案.json`，例如：

```json
{
  "mode": "pro",
  "question": "若要求至少用三次，两种样品中哪种值得继续试用？",
  "evidence": "示例记录，非通用事实：样品甲在第二次使用后破损。样品乙第四次检查未见破损。",
  "seats": ["codex/gpt-6.2-sol", "claude/claude-sonnet-5-5", "agy/gemini-4-neon-medium"],
  "rounds": 2,
  "retries": 0
}
```

所有席位都会收到问题、材料和必要的任务要求；后续会跨厂商发送匿名稿件，Pro 还发送[结构化互评意见](../../docs/shared-core.md)、核验台账、裁判稿。匿名只移除系统身份映射并检查常见自报，不防写作风格或内容暴露身份。**不要提交任何不允许发给全部收件方的资料。** 主持整理还会消耗当前 Hermes 会话的额度。确认码绑定场次、输入、角色和代码版本，不是密码。任何有本机同账户终端权限的人都可能调用本程序。

```sh
# 本人审阅本场完整方案、确认外发范围和订阅限制后，手工填入该场的值
rt start "$ID" "$CODE" --approve-data --subscription-only
rt wait "$ID"        # 等待状态改变，不派发；终端退出不等于取消
rt show "$ID"        # 也可随时查看
rt stop "$ID"        # 请求停止；不能撤回已送出的数据或费用
```

- `planned` 仅本地；`running` 由用户级 transient unit 接管，脱离当前对话，不保证重启后自动续跑。`wait` 可用 Hermes 后台终端完成通知，断线后从同一会话 `show`。会话 scope 使用 Hermes 的会话标识；无会话标识的本地 CLI 共用本机 CLI 历史。
- `paused` 先排除忙锁、订阅或冷却问题，重新批准后 `rt resume "$ID" "$CODE" --approve-data --subscription-only`。只复用输入和原稿哈希一致的回执。默认不重试。`retries: 1` 允许全场额外一次：Plus/Pro 讨论的明确格式或硬篇幅错误可自动重答，或明确限额/鉴权拒绝后由本人选择恢复。多项失败、`failed`、`stopped`、`uncertain` 不自动重放。未确认的投递即使没有拿到结果，也可能已经消耗额度。
- `awaiting_host`：主持只根据 `show` 中 `brief` 与 `audit` 提炼，不另写一份独立答案。把四个非空二级章节 `## 主持摘要`、`## 共识与分歧`、`## 讨论中的关键变化`、`## 需要注意` 写入私有文件，用 `rt finish "$ID" < 摘要.md` 完成。桌面场次改用 `rt --desktop show "$ID"`、`rt --desktop finish "$ID" < 摘要.md`。复查不通过不得作为可采纳建议。
- `done`：`rt report "$ID"` 读取同一份报告，不再调用席位。`rt export "$ID"` 写入 `devlab-draft.md`，仅为人工核对用的草稿，不自动派工或发布。所有模型输出一律当作不可信文本，不执行命令，不自动打开链接或渲染远程图片。

## 三种模式的边界

| 模式 | 默认 | 行为 |
|---|---|---|
| Lite | 两席一轮 | 原 Lite 模板与解析器；可选匿名互看修订，直接交付，不额外召集投票 |
| Plus | 三席两轮 | 原 Plus 的角色、任务渲染、逐席验收、篇幅检查、登记、汇总及拼装。成员只回传文本，宿主写文件；未通过验收不伪造成功 |
| Pro | 三席两轮 + 3 次评审 | 在 Plus 讨论基础上，对冻结资料做核验、匿名裁判、不同厂商复查；复用 Pro 的主张分档与方案判定函数 |

每场 2–6 个不同型号，至少两家，1–5 轮。不同厂商可并行，同厂商串行。Pro 可在 JSON 中单独设置 `verify`、`judge`、`review`，裁判和复查必须跨厂商。角色是新上下文，不等于从未参与讨论的厂商。**这里不是 OpenClaw Pro 的自动联网调查流程。** 需外部检索时先由主持按授权查阅并核对，把来源、日期和原文放入 `evidence`，再生成计划。核验返回支持及反证，程序检查引文是否逐字命中并记录偏移；单一材料包不据此判为强证据。没有可核验资料即保留不确定性。程序不能判断来源真实性、是否漏掉重要事实或语义引用是否恰当。

## 执行器与隔离边界

- 适配协议基线：Codex CLI 0.179.0（app-server stdio）、Claude Code 2.1.353（单轮 JSON）、Antigravity CLI 1.6.1（stream-json）。需要 `/usr/bin/bwrap` 支持用户命名空间、`--disable-userns`、`--ro-bind-fd`，以及 `/usr/local/bin` 或 `/usr/bin` 中链接到受信 `/usr` 或 `/opt` 的原生程序。Codex 支持官方 npm 包中的原生程序。安装器不下载 CLI，不处理登录。仅安装在用户可写 `~/.local/bin` 的模型程序会被拒绝。
- 每次派发使用私有临时 HOME、空工作区、清空的环境和只读的该厂商登录文件；不挂载项目、其他厂商凭据或 Hermes 历史。CLI 必须联网，网络命名空间与宿主共享，**不是出站域名防火墙**。只应安装可信的官方 CLI；禁用/限制工具并检查回执，不等于能撤销第三方程序已经执行的行为。只读登录过期请在沙箱外用厂商 CLI 自行登录。
- 型号按 CLI 能提供的回执核对：Codex 比对临时线程前后信息和完成事件，Claude 核对 `modelUsage`，Antigravity 核对初始化型号及结果中可用的型号字段。它们不是对服务端路由的独立证明。CLI 更新导致字段变化时应先离线检查，不能用请求值伪造回执。
- 测试：在 Hermes 自身 Python 环境运行 `python -IB -m unittest discover -s hosts/hermes/tests` 以覆盖 FastAPI 路由；缺依赖时这组会跳过。另用 `node --test hosts/hermes/tests/test_desktop.mjs` 检查组件。测试中的席位回执是测试夹具，不能证明订阅可用。桌面鉴权依赖当前 Hermes 的 Dashboard 接口，升级后应复测；不应为通过验证而放宽认证。

## 本地数据与卸载

状态、任务稿、回执、报告均在 `~/.local/state/roundtable/<id>/`；私有权限，非加密。保留到所有者主动清理；不写入仓库，不向其他群聊注入消息。版本更新使用 `manage.py update`，旧场次需要旧核心，不要清理版本目录。要卸载，先停止活动场次，执行 `hermes -p default plugins disable roundtable`，把上面三个安装目录移至私有备份目录，再重载 Desktop 与 Dashboard。如曾新建专用 profile，确认无其他数据再用 Hermes 的 profile 管理命令处理。共享版本库与其他宿主共用，卸载 Hermes 时不要删除。配置备份可能含密钥，不上传，也不要直接覆盖后来修改的配置。