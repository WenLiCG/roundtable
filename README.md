# Roundtable · 多 AI 圆桌讨论

一套讨论核心，多个 Agent 入口。Lite 收集独立意见，Plus 多轮匿名互审，Pro 再对冻结材料做核验、裁判和异厂商复查。支持 2–6 席、1–5 轮。默认中文。**共享的是代码和判定标准，不是对话、授权或自动付费权限。**

## 选择入口

| 使用环境 | 接入说明 |
|---|---|
| OpenClaw，需要跟随共享核心升级 | [共享版专用工作区](hosts/openclaw/README.md)，一次性切换工作区到 `hosts/openclaw/` |
| Hermes Agent | [技能、独立 profile 与 Desktop](hosts/hermes/README.md) |
| 其他 Agent、自动化或本地终端 | [CLI](hosts/generic/README.md) · [MCP stdio（只建场和查询）](hosts/generic/MCP.md) · [Python 调用](docs/shared-core.md) |
| 已使用 OpenClaw 原生工作区及控件 | 原有命令、存档和 `sessions_spawn` 保留，见下文，不自动迁移 |

共享入口在同一受信 Linux 用户下共用版本。需要 Python 3.11+；真实执行另需用户级 systemd、bubblewrap、模型 CLI 及本人订阅许可。从核实过的**完整仓库**根目录运行：

```sh
python3 -IB manage.py update   # 从当前本地源码安装，非跟踪远端 main
python3 -IB manage.py status
printf '%s' '两种样品包装怎么选？' | python3 -IB hosts/generic/entry.py --client demo plan --mode lite
```

`plan` 只生成提案，不调用模型。一次 `update` 切换所有共享入口的**新场次**，旧场次固定原版。回退用 `python3 -IB manage.py rollback`。详见[架构与验收](docs/shared-core.md)、[版本管理](docs/releases.md)。不要把开发目录、技能文件或 `current` 手动覆盖到正在运行的工作区。

## OpenClaw 旧版原生工作区

下文描述兼容入口，不是共享版安装步骤。原生 Lite 可以追加表态，原生 Pro 含检索；共享版 Lite 不追加投票，Pro 仅用事先核对过的材料。旧包不含共享核心安装器。

## 三种模式

| 模式 | 主持方式 | 流程与用途 |
|---|---|---|
| Lite | 固定 Python 脚本 | 独立作答 → 互看匿名参考改稿 → 相互表态，脚本统计共识；适合快速收集多角度意见 |
| Plus | 当前会话模型 | 独立作答 → 匿名互审改稿；主持整理共识和分歧，不另写第四份答案 |
| Pro | 当前会话模型 + 一位裁判 + 终稿复查 | 检索、证据台账、匿名评审与分档；适合需要查证的重要判断 |

多模型一致不等于事实正确。Pro 的材料覆盖和检查也不能替代必要的专业判断。

## 仓库结构

本仓库采用 **OpenClaw 智能体工作区模板** 布局，而不是只有一个可任意移动的 SKILL.md：

```text
AGENTS.md                    # 专用入口及成员边界
settings.json                # 默认模式
lite/settings.json           # Lite 阵容与轮数
plus/settings.json           # Plus 阵容与轮数
pro/team-settings.json       # Pro 阵容、裁判、复查与检索设置
skills/roundtable/
  SKILL.md                   # 技能入口
  INSTALL.md                 # 维护说明
  scripts/                   # 分流、话题设置、测试、发布
  engines/{lite,plus,pro}/    # 三套引擎、流程、模板和测试
```

## 安装与环境

1. 安装并配置 [OpenClaw](https://github.com/openclaw/openclaw)。Python **3.10+**（含 `zoneinfo`）；Python 逻辑使用标准库，不需要额外 pip 依赖。
2. 将仓库克隆到一个**新的专用工作区**：

   ```bash
   git clone https://github.com/WenLiCG/roundtable.git roundtable-workspace
   cd roundtable-workspace
   python3 -I skills/roundtable/scripts/roundtable.py test
   ```

3. 在 OpenClaw 的智能体设置中创建 ID 为 **`roundtable`** 的智能体，工作区指向该目录，并选择一个已配置的主持模型。不要直接用模板覆盖已有工作区的 AGENTS.md 或配置。
4. 将 Lite、Plus、Pro 的设置文件里的模型 ID 改为你的 OpenClaw 实际可调用的模型；Pro 还需配置裁判、复查和检索能力。随附模型名是原始示例，**不是可用性保证**，也没有附带任何 API 密钥、模型额度或第三方账户。
5. 给主持配置流程所需的文件、命令、检索与子任务工具。完整流程见各引擎 `MODE.md` 和 Pro 的 `references/runtime.md`。不同版本的子任务工具接口可能不同，应按当前 OpenClaw 的工具签名调用。
6. 先检查分流，再用一个短问题验证实际模型调用和结果交付：

   ```bash
   python3 -I skills/roundtable/scripts/roundtable.py route \
     --session-key agent:roundtable:main
   python3 -I skills/roundtable/scripts/roundtable.py status
   ```

### Lite 兼容性注意

Lite 使用 Linux 的 `fcntl`，聊天后台运行依赖用户级 systemd 和 OpenClaw CLI；模型调用依赖 `openclaw agent exec`，自动投递依赖部署版本提供相应 Gateway 方法并允许调用。公开版代码保留原实现，不保证所有平台或 OpenClaw 版本都支持这些接口。

可先用前台模式测试（**会产生真实模型调用和相应费用**）：

```bash
python3 -I skills/roundtable/engines/lite/scripts/rtl.py ask "你的问题"
```

后台运行、消息交付和子任务调用必须服从部署环境的工具与权限策略；如果当前策略不允许，不应绕过策略。

## 使用

在专用智能体中直接提问；文字可指定“用 Lite / Plus / Pro 讨论”。没有话题设置时默认 **Plus**。默认三个讨论席、三轮；其余模型、轮数与评审配置见各模式设置文件。

输入框中的模式下拉、增减席位和评审按钮属于另一个 **`roundtable-controls` UI 插件，未包含在本仓库**。不安装该插件也可以使用默认设置及流程支持的文字/命令参数。变更仅影响新场次，已开始的场次使用冻结设置。

## 测试与版本

- 统一技能版本：`1.0.0`。
- 引擎版本：Lite `1.3`、Plus `1.3`、Pro `10.6`。
- 运行所有回归测试：`python3 -I skills/roundtable/scripts/roundtable.py test`。
- 测试覆盖脚本和协议校验；**不代表已经在你的环境中完成真实多模型端到端验收**。
- 维护及本地打包：见 [INSTALL.md](skills/roundtable/INSTALL.md)。本地 `release` 会包含工作区模板文件和设置，不要把个人资料或凭据写进这些文件后公开上传。

## 隐私与安全

仓库不包含原部署的对话、讨论运行记录、附件、凭据、会话选择或本机用户资料。运行数据默认由 `.gitignore` 排除；推送前仍应检查 `git diff --cached`。

成员访问范围由任务协议约定，**不是强制安全沙箱**。建议使用独立工作区，按实际 OpenClaw 版本配置工具权限；讨论结论不构成对外发布、部署、修改项目或付费操作的授权。

## 许可

当前未指定开源许可证。公开可见不代表获得了额外的使用、修改或分发授权；如需采用特定开源许可证，请先由仓库所有者确认。



# 附录：历史审查记录

> 下文保留原版本的检查记录和旧行号，不表示当前测试结果，也不是 Hermes 的安装说明。请以当前源码及回归测试为准。

## 审查结论：核心协议设计扎实，需优先修复跨引擎合并与解析边界上的 4 项 P1 缺陷

`roundtable`（统一技能版本 `1.0.0`，含 Lite `1.3`、Plus `1.3`、Pro `10.6`）面向 [OpenClaw](https://github.com/openclaw/openclaw) 智能体工作区构建了一套零第三方 Python 依赖的多 AI 圆桌编排系统。项目最突出的工程优势在于**克制的技术选型**（纯 Python 3.10+ 标准库 + 原子文件状态机）以及 **Pro 模式严谨的学术与工程闭环**——参考 [Debate or Vote](https://arxiv.org/html/2508.17536v2)、[More Debate, Same Evidence](https://arxiv.org/html/2608.00243v1) 与 [Can LLM Agents Really Debate?](https://arxiv.org/html/2511.07784v1) 的研究结论，把容易流于“盲目从众”的多智能体辩论收敛为**模型/检索/职责三层独立 + 机械引文核对 + 来源家族合并 + 确定性判定表算档**。

本次全量代码审查未发现导致宿主机失陷或历史归档静默损毁的 `P0` 级事故；实质风险集中在 **v1.0.0 将三套独立引擎合并并扩容至 2–6 席 / 固定轮数时产生的跨模块断层**，以及 **Pro 底层 Markdown/台账解析器的边界漏洞**。全仓共确认 **9 项已复现缺陷（4 项 P1、5 项 P2）**、**3 项待验证运行期风险**与 **3 项可选优化建议**。

### 审查范围与验证基线

| 审查模块 | 核心文件范围 | 代码与模板规模 | 验证状态 | 结果摘要 |
| :--- | :--- | ---: | :--- | :--- |
| 统一入口与话题设置 | `AGENTS.md`、`SKILL.md`、`scripts/roundtable.py`、`scripts/topic_selection.py` | 约 700 行 | 已执行单测 + 探针 | 14/14 单测通过；探针复现 `route` 命令拼接未转义与终态判定不一致 |
| Lite 引擎 | `engines/lite/MODE.md`、`scripts/rtl.py`、`scripts/length_policy.py`、`templates/*` | 约 1,850 行 | 已执行单测 | 26/27 单测通过；1 项因新环境无 `openclaw` 命令触发 `SystemExit(2)` |
| Plus 引擎 | `engines/plus/MODE.md`、`scripts/rt.py`、`scripts/length_policy.py`、`templates/*` | 约 1,730 行 | 已执行单测 + 探针 | 27/27 单测通过；探针复现 `VENDOR_RE` 词边界误报与缺少 `cancel` 终态 |
| Pro 引擎与打包模块 | `engines/pro/MODE.md`、`scripts/debate.py`、`scripts/mad/*.py`、`references/*` | 约 6,920 行 | 已执行单测 + 探针 | 157/157 单测通过；探针复现围栏截断、反证洗白、D–F 角色冲突与打包漏项 |
| OpenClaw 宿主联调 | `openclaw agent exec`、`chat.inject`、`sessions_spawn/yield`、`systemd --user` | 运行时外部接口 | 仅静态分析 | 沙箱无真实 Gateway 与外部模型凭据，相关并发/信号交互归入“待验证风险” |

## 全链路架构与业务模型理解

### 端到端业务流转链路

1. **会话接管与统一分流（用户操作 → 入口路由）**：用户在专用智能体 `roundtable` 提问，并可通过外部 Control UI 插件（`roundtable-controls`）在 `<工作区>/.roundtable/<sha256(session_key)>.json` 中按话题持久化模式（`lite` / `plus` / `pro`）、2–6 个讨论席位（`A`–`F`）、总轮数（`1`–`5`）及 Pro 裁判与复查模型。每条消息到达后，入口先执行 `roundtable.py route --session-key KEY`，按“本条文字显式指定 > 话题下拉框设置 > 各模式默认配置文件 > 根目录 `settings.json`”的四级优先级解析出目标模式、流程文档路径及本话题的 `latest_run` / `unfinished_runs`。
2. **场次配置冻结（接口 → 状态存储）**：新建场次时，各引擎读取话题配置并写入场次专属 `run.json`（使用写临时文件再 `replace` 的原子落盘方式）。后续修改下拉框或默认设置仅影响新场次，进行中的场次从自身 `run.json` 续跑，保障前后轮次上下文与模型阵容一致。
3. **分模式多轮执行（业务逻辑 → 子代理/CLI 调度）**：
   - **Lite（零主持开销）**：入口模型只执行 `rtl.py start` 并原样返回最后一行提示；后台进程通过 `systemd-run --user`（或脱离会话的 `Popen`）拉起 `ThreadPoolExecutor` 并发调用 `openclaw agent exec`，依次完成首轮独立作答、随机匿名参考改稿、N×(N−1) 有向 JSON 表态解析与最大团共识统计，最后经 `gateway call chat.inject` 分片贴回对话。
   - **Plus（轻量主持汇总）**：当前会话模型担任主持，`rt.py` 负责渲染带视角分工（A 建构、B 找错、C 替代与量化、D 落地、E 风险审查、F 使用者视角）的任务文件并输出 `sessions_spawn` 参数；每轮派发后立即 `sessions_yield` 结束回合避免轮询竞态；唤醒后通过 `rt.py check` 校验章节结构、结束标记与 `length_policy` 硬上限（格式重试与字数压缩共享最多 1 次重试额度，压缩失败自动回退保留原实质稿），最后由主持依据 `digest-input.md` 撰写分层共识摘要并拼装 `reply.md` 与 `final.md`。
   - **Pro（严格证据辩论）**：面向高风险决策与核查。经历 `P0 问题包 → [HELPER 检索员] → R0 独立盲答 → quotes 机械摘录核对与主持台账（ledger.md）→ 分诊（独立一致 / 同源定向核验 VERIFY / 争议辩论轮 freeze + R1..RN）→ judge-input 匿名化与来源快照覆盖检查 → JUDGE 单一独立裁判 → verdict 按判定表确定性重算档位 → [产出型合并与非作者 REVIEW] → reveal 公开映射 → audit & check 自检交付`。

### 架构亮点与设计取舍评估

- **状态可恢复与防篡改闭环**：Pro 对问题包、冻结输入目录、裁判材料目录、已验收正式稿均计算 SHA-256 指纹，派发前、验收时、终检时三重校验，杜绝主持模型中途私改问题或覆盖已验收稿。
- **投递幂等与保守容错（Lite）**：`rtl.py` 将生成状态与分片投递状态解耦，发送前先持久化为 `unknown`，仅在确证网关预检失败（凭证缺失或会话不存在）时才记为 `failed` 允许 `resend` 零模型调用补发，超时或未知错误绝不盲目重发，避免刷屏重复投递。
- **用规则取代昂贵的双裁判（Pro）**：通过 `mad/judge.py` 的 `compute_labels` 与 `option_status` 将证据强度与前提最弱环节传递写成确定性代码，当独立裁判与优选方案同厂商且存在同档竞争方案时自动封顶为“只能条件式推荐”，以极低成本消除了单裁判同厂商偏见。

## 一、已确认缺陷（均已在沙箱复现）

### P1-1：Pro 二级标题解析器忽略代码块围栏，导致含代码块的席位立场被截断并污染裁判输入

1. **问题及优先级**：`P1`（明显影响核心功能与裁判输入完整性）。
2. **位置或证据**：`skills/roundtable/engines/pro/scripts/mad/common.py` 第 `195–216` 行（`_heading_spans`、`sections`）。对比 `engines/lite/scripts/rtl.py:299-306` 与 `engines/plus/scripts/rt.py:118-128`，Lite 和 Plus 均实现了 `FENCE_RE` 围栏跟踪，唯独 Pro 缺失。
3. **触发条件与实际影响**：在技术设计、配置或代码评审讨论中，只要任一席位在 `## 当前完整立场`（或主持在 `problem.md`、`final.md`）的三反引号代码块内写出以 `## ` 开头的注释或 Markdown 示例（如 YAML/Shell 注释 `## 生产环境参数`），`common.section(text, "当前完整立场")` 就会在代码块内部提前截断。沙箱探针实测确认双重后果：
   - 席位在代码块之后的全部核心结论与依赖主张编号丢失；
   - 截断处留下未闭合的 ```` ``` ```` 围栏，在 `freeze` 或 `judge-input` 拼装 `positions.md` 时，会把后续“方案乙”“方案丙”的二级标题全部吞进同一个未闭合代码块，直接破坏辩论轮和匿名裁判的输入结构。
4. **根因分析**：`_heading_spans` 逐行判断 `line.startswith("## ")` 时未跟踪 CommonMark 围栏代码块（```` ``` ```` 或 `~~~`）的开启与闭合状态。
5. **最小可行修复建议**：在 `mad/common.py` 的 `_heading_spans` 中增加围栏状态机（开启围栏记录字符与长度，遇到不少于开启长度的同类闭合围栏前跳过二级标题切分）：

```python
FENCE_OPEN_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")

def _heading_spans(text):
    """[(标题名, 标题行起点, 正文起点, 本节终点)]，只看围栏外的二级标题。"""
    spans, pos, cur, fenced = [], 0, None, None
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        m = FENCE_OPEN_RE.match(stripped)
        if fenced:
            if m and m.group(1)[0] == fenced[0] and len(m.group(1)) >= len(fenced) and not m.group(2).strip():
                fenced = None
            pos += len(line)
            continue
        if m:
            fenced = m.group(1)
            pos += len(line)
            continue
        if line.startswith("## "):
            if cur:
                spans.append((cur[0], cur[1], cur[2], pos))
            cur = (heading_name(stripped), pos, pos + len(line))
        pos += len(line)
    if cur:
        spans.append((cur[0], cur[1], cur[2], pos))
    return spans
```

6. **验证方法**：在 `engines/pro/scripts/tests/test_debate.py` 新增单测，构造 `## 当前完整立场` 内含 ```` ```yaml\n## 注释标题\ntimeout: 30\n``` ```` 及后续结论文本的席位稿，断言 `common.section()` 完整提取整节且 `cmd_judge_input` 生成的 `positions.md` 方案数量与围栏闭合完整。

### P1-2：Pro 材料覆盖门控将“已被强反证推翻”的主张误洗白为“未核验”，且未过滤 D 级支持快照

1. **问题及优先级**：`P1`（扭曲核心证据裁决结果与主张定性）。
2. **位置或证据**：`skills/roundtable/engines/pro/scripts/mad/coverage.py` 第 `34–45` 行（`coverage`）与 `mad/judge.py` 第 `798–804` 行（`compute_verdict`）。
3. **触发条件与实际影响**：
   - **场景 A（反证被抹除）**：高关键事实主张 `K1` 无正面支持（`支持 无`），但存在已附原文快照的 A 级直接反证 `E1`（例如官方文档明确否定某特性，裁判在 JSON 中判为 `support="无", counter="强于支持", universal_counterexample=True, label="推翻"`）。由于 `sup` 为空，`coverage.py:44` 计算 `complete = bool(sup & available) and not missing` 恒为 `False`；随后 `judge.py:801-803` 强行执行 `c["support"], c["counter"] = "无", "无"` 与 `c["universal_counterexample"] = False`，**把已被铁证推翻的 `K1` 洗白成 `未核验`**，并在预检中报出虚假的 `K1 材料覆盖不足` 警告（沙箱探针已复现）。
   - **场景 B（D 级快照绕过支持门控）**：`coverage.py:38` 提取 `sup` 时未检查证据等级。若 `K1` 同时列了未附快照的 A 级证据 `E1` 和已附快照但已被判 `等级 D`（不计权）的证据 `E9`，`bool(sup & available)` 依然为 `True`，使缺核心原文快照的主张仍可被判为 `稳固`。
4. **根因分析**：用单一布尔值 `complete` 混同了“正面支持证据是否有快照支撑”和“关键反证是否有快照支撑”，并在不满足时粗暴清零了反证字段。
5. **最小可行修复建议**：
   - 在 `coverage.py` 中过滤掉 `等级 D` 与 `未核验` 的支持证据得到 `valid_sup`，分别输出 `support_covered: bool(valid_sup & available)` 与 `opposition_covered: not missing`，并仅在“主张在台账中存在非 D 级支持证据却无一附快照，或关键 A/B 级反证缺快照”时才在 `scan_judge_input` 提示缺快照。
   - 在 `judge.py:800-804` 中改为定向降级：若 `not row["support_covered"]`，仅将 `c["support"] = "无"`（保留 `counter` 与 `universal_counterexample`，使 `推翻` 维持 `推翻`）；若 `not row["opposition_covered"]` 且 `c["support"] in ("强", "中")`，将 `c["support"]` 降为 `"无"` 以阻止在缺失关键反证原文的情况下给出推荐。
6. **验证方法**：在 `engines/pro/scripts/tests/test_batches123.py` 增加两条测试：① `支持 无 | 反对 E1（等级 A，已附快照）` 的主张在 `verdict` 后计算标签仍为 `推翻` 且 `scan_judge_input` 零警告；② `支持 E1（等级 A，无快照）, E2（等级 D，有快照）` 的主张在 `verdict` 中无法获评 `稳固`。

### P1-3：`roundtable.py route` 会话键校验过宽且未做 Shell 转义，存在命令注入隐患并与 `rtl.py` 规则脱节

1. **问题及优先级**：`P1`（权限与命令执行安全边界缺陷）。
2. **位置或证据**：`skills/roundtable/scripts/topic_selection.py` 第 `58–61` 行（`selection_path`）与 `skills/roundtable/scripts/roundtable.py` 第 `24`、`83–85` 行（`LITE_START.format(key=a.session_key)`）。
3. **触发条件与实际影响**：`topic_selection.py` 仅校验 `session_key.startswith("agent:roundtable:")` 及长度不超过 512，未限制允许字符；而 `roundtable.py` 在 Lite 模式下直接用字符串格式化生成 `out["command"]`，且 `AGENTS.md:9` 明确指示入口模型直接运行输出的 `command`。沙箱实测执行 `roundtable.py route --mode lite --session-key "agent:roundtable:main; echo INJECTED"` 返回码为 `0`，输出 `"command": "python3 -I ... rtl.py start --session-key agent:roundtable:main; echo INJECTED"`。即便不含恶意负载，含空格或特殊字符的会话键在 `route` 阶段通过后也会在 `rtl.py:924`（`SESSION_KEY_RE`）失败。
4. **根因分析**：会话键合法字符契约分散在 `rtl.py` 而未下沉至共享模块 `topic_selection.py`，且构造 Shell 命令字符串时未使用 `shlex.quote`。
5. **最小可行修复建议**：
   - 在 `topic_selection.py` 定义 `SESSION_KEY_RE = re.compile(r"^agent:[a-z0-9][a-z0-9-]*:[A-Za-z0-9:._-]+$")`，在 `selection_path()` 中统一拦截不匹配键；
   - 在 `roundtable.py:84` 改用 `shlex.quote(a.session_key)` 生成 `out["command"]`。
6. **验证方法**：在 `scripts/tests/test_roundtable.py` 增加包含 `;`、空格、`$()`、反引号及非法字符的 `--session-key` 用例，断言 `route` 统一返回退出码 `2` 与 JSON `error`。

### P1-4：Pro 模式 4–6 席（D/E/F）扩展遗漏角色映射，任务包向新增席位注入自相矛盾的职责指令

1. **问题及优先级**：`P1`（多席位核心提示词协议污染）。
2. **位置或证据**：`skills/roundtable/engines/pro/scripts/mad/tasks.py` 第 `298`、`399` 行；`engines/pro/references/templates/judge.md` 第 `10` 行；`engines/pro/MODE.md` 第 `3`、`30`、`39` 行。
3. **触发条件与实际影响**：当用户在 Pro 模式启用 4–6 席（D 落地者、E 风险审查者、F 用户代言者）时，`tasks.py:399` 仍硬编码 `'建构者' if seat == 'A' else '证伪者' if seat == 'B' else '替代与量化'`。沙箱实测渲染出的 `tasks/R0-D.a1.md` 前文载入 `seat-D.md` 写明 `【席位 D · 落地者】`，文末 `task-vars.md` 却写 `你的角色：席位 D（替代与量化）`，同一任务包内角色指令直接冲突；同时 `log.md` 第 `298` 行固定写死三席职责，`judge.md:10` 固定写 `以甲/乙/丙标记`（未动态展示丁/戊/己），`pro/MODE.md` 标题仍为 `v10.5` 且正文写死三席。
4. **根因分析**：v10.6 扩展六席时仅新增了 `seat-D/E/F.md` 并更新了 `judge.py` 匿名替换正则，遗漏了 `tasks.py` 的角色名读取与文档同步，且 `test_six_seats.py` 只测了 `cmd_init` 未测 `cmd_task`。
5. **最小可行修复建议**：
   - 在 `tasks.py` 定义 `SEAT_ROLES = {"A": "建构者", "B": "证伪者", "C": "替代与量化", "D": "落地者", "E": "风险审查者", "F": "用户代言者"}`（或从 `seat-{seat}.md` 首行提取），用于第 `399` 行 `role_desc` 与第 `298` 行 `log.md` 的动态职责列表（按本场实际 `models` 输出）；
   - 将 `judge.md:10` 改为 `方案以 {{OPTION_NAMES}} 标记，顺序随机`；同步更新 `pro/MODE.md` 版本号与 2–6 席说明。
6. **验证方法**：在 `engines/pro/scripts/tests/test_six_seats.py` 中对 A–F 六席调用 `tasks.cmd_task(run, f"R0-{s}", {})`，断言生成的任务文件不包含错误的 `替代与量化` 字样，且 `log.md` 完整包含本场全部席位职责。

### P2-1：Lite 单测隐式依赖宿主机全局 `openclaw` 命令，新克隆与 CI 环境执行 `roundtable.py test` 必现失败

1. **问题及优先级**：`P2`（阻断新环境回归验证与 `release` 打包流水线）。
2. **位置或证据**：`skills/roundtable/engines/lite/scripts/test_rtl.py` 第 `380–390` 行（`test_gateway_rejections_require_proven_preflight_failure`）及 `rtl.py` 第 `127–133` 行（`openclaw_bin`）。
3. **触发条件与实际影响**：按 `README.md:38-40` 在未预装 `openclaw` 的机器或 CI 容器中运行 `python3 -I skills/roundtable/scripts/roundtable.py test` 时，该测试重新加载了一个干净的 `rtl.py` 模块实例，只 Mock 了 `module.subprocess.run` 而未 Mock `module.openclaw_bin`（也未设置环境变量 `RTL_OPENCLAW`），导致进入 `gateway_call` 第一行调用 `openclaw_bin()` 时直接执行 `die("找不到 openclaw 命令")` 抛出 `SystemExit: 2`。由于 `roundtable.py release` 强依赖全部测试通过，干净环境下发布命令同样被阻断。
4. **根因分析**：原开发机存在 `~/.openclaw/tools/node/bin/openclaw`（命中 `rtl.py:130`），掩盖了离线单测对外部二进制路径的耦合。
5. **最小可行修复建议**：在 `test_rtl.py` 第 `382` 行 `spec.loader.exec_module(module)` 之后补一行 `module.openclaw_bin = lambda: "openclaw"`。
6. **验证方法**：在无 `openclaw` 命令的隔离环境中执行 `python3 -I skills/roundtable/scripts/roundtable.py test`，验证共用、Lite、Plus、Pro 四组共 225 个用例全部通过且返回码为 `0`。

### P2-2：Pro 固定总轮数（`round_policy="fixed"`）仅落盘未接入流程门控，且与 `max-rounds` 修改失步

1. **问题及优先级**：`P2`（局部协议约束空转、状态字段不一致）。
2. **位置或证据**：`skills/roundtable/engines/pro/scripts/mad/tasks.py` 第 `253–271`、`1000–1014` 行；`mad/judge.py` 第 `412–430` 行；`mad/check.py` 第 `173–185` 行。
3. **触发条件与实际影响**：全仓检索确认 `round_policy` 与 `discussion_rounds` 仅在 `cmd_init` 写入 `run.json`，没有任何后续命令读取。当用户在话题下拉框选择 3 轮或传 `--rounds 3`（期望固定执行 R0 + R1 + R2）时，若主持模型按 `pro/MODE.md` 第 3.3 节常规自适应分支在 R0 后直接执行 `judge-input` 与 `check`，脚本不会发出任何拦截或降级提示；此外中途执行 `debate.py max-rounds <场次> 1` 时只修改了 `max_debate_rounds`，导致 `discussion_rounds` 仍保留旧值产生元数据矛盾。
4. **根因分析**：v10.4 增加固定轮数模式时仅在文档末尾补充了自然语言说明，未将其转化为 `judge-input` 与 `check` 的可计算校验规则。
5. **最小可行修复建议**：
   - 在 `tasks.py:cmd_max_rounds` 中，若 `run["settings"].get("round_policy") == "fixed"`，同步更新 `run["settings"]["discussion_rounds"] = n + 1`；
   - 在 `check.py:check_v10`（以及 `judge.py:cmd_judge_input` 预检）中补充检查：当 `s.get("round_policy") == "fixed"`、存活席位不少于 2 席且实际完成的辩论轮数小于 `s["max_debate_rounds"]` 时，记录 `WARN(..., degrade=True)` 要求在“流程完整度”中披露提前收尾原因（如用户中途喊停），否则阻止标为“完整”。
6. **验证方法**：在 `test_topic_roles.py` 中初始化 `--rounds 3` 场次，模拟仅完成 R0 即生成裁判材料并运行 `check`，验证触发降级警告；同时验证 `cmd_max_rounds` 后 `discussion_rounds` 与 `max_debate_rounds + 1` 保持一致。

### P2-3：三引擎场次终态判定口径不一，崩溃或中途取消场次会长期滞留 `unfinished_runs`

1. **问题及优先级**：`P2`（影响多轮对话状态路由可靠性）。
2. **位置或证据**：`skills/roundtable/scripts/roundtable.py` 第 `54–60` 行；`engines/plus/scripts/rt.py`；`engines/pro/scripts/mad/tasks.py`。
3. **触发条件与实际影响**：`SKILL.md` 规定当用户补充信息或询问进度时优先处理 `route` 返回的 `unfinished_runs`。但当前 `roundtable.py` 对三套引擎使用三套不同的结束判定：
   - **Lite**：仅看 `status not in ("created", "pending", "running")`，不调 `is_alive()`。一旦后台进程因容器重启或信号意外死亡，`rtl.py start` 虽允许新开场次，但旧场次在 `route` 中永远处于 `unfinished_runs`；
   - **Plus / Pro**：Plus 看 `bool(data.get("finished_at"))`，Pro 看 `(d / "final.md").is_file()`，且两套脚本均无场次级 `cancel` 命令。若用户中途要求停止且不要求整理残稿，或首轮全员因配额失败退出，该场次将永久留在 `unfinished_runs` 中干扰同一话题的后续提问。
4. **根因分析**：各引擎早期独立演进，`run.json` 缺少统一的终态契约与显式取消入口。
5. **最小可行修复建议**：
   - 为 `rt.py` 和 `debate.py` 各增加 `cancel <场次> [--reason ...]` 命令，写入 `status: "cancelled"` 与 `finished_at`；
   - 在 `roundtable.py:runs()` 中统一优先识别 `data.get("status") in ("done", "failed", "cancelled")` 或 `bool(data.get("finished_at"))`；对 Lite 的 `"running"` 场次检查 `pid` / `unit` 存活状态（已死进程标记为已中断而非未结束在跑）。
6. **验证方法**：在 `scripts/tests/test_roundtable.py` 补充崩溃 Lite 场次及取消后的 Plus/Pro 场次测试，断言 `unfinished_runs` 不再残留僵尸记录。

### P2-4：`release.py` 打包清单遗漏 `.gitignore` 与 `README.md`，导出工作区存在运行数据误提交风险

1. **问题及优先级**：`P2`（发布包完整性与隐私防呆缺失）。
2. **位置或证据**：`skills/roundtable/engines/pro/scripts/mad/release.py` 第 `15–16`、`88–90` 行；`scripts/roundtable.py` 第 `111–115` 行。
3. **触发条件与实际影响**：
   - `MANIFEST` 仅打包了 `AGENTS.md`、各 `settings.json` 与 `skills/roundtable`，遗漏了根目录 `.gitignore` 与 `README.md`。用户解压发布包初始化 Git 仓库时，运行期生成的 `pro/.host/`（含未公开映射与网页缓存）、`lite/runs/`、`.roundtable/` 与 `.env` 不会被自动忽略，违背 `README.md:82` 的默认排除承诺；
   - 活跃场次预检分裂：`roundtable.py release` 只查 Lite 和 Pro，漏查 Plus；直接运行 `debate.py release` 则只查 Pro，漏查 Lite 和 Plus。
4. **根因分析**：打包清单沿用了旧版 Pro 单引擎结构，未对齐三合一工作区模板根目录。
5. **最小可行修复建议**：将 `".gitignore"` 与 `"README.md"` 加入 `release.py` 的 `MANIFEST`；在 `release.py:cmd_release` 内统一检查 Lite、Plus、Pro 三种模式的活跃运行状态。
6. **验证方法**：在 `test_batches123.py` 的 `test_release_integrity_and_recoverable_old_package` 中断言生成的压缩包内存在 `roundtable-openclaw/workspace/.gitignore` 与 `README.md`。

### P2-5：Pro 台账编号提取缺少连字符边界、Plus 模型名检测缺少英文词边界

1. **问题及优先级**：`P2`（台账校验漏报与身份泄露检测误报）。
2. **位置或证据**：`skills/roundtable/engines/pro/scripts/mad/judge.py` 第 `88–93` 行（`_ids_after`）；`engines/plus/scripts/rt.py` 第 `36`、`185–187` 行（`VENDOR_RE`）。
3. **触发条件与实际影响**：
   - `judge.py:92` 使用 `(?<![A-Za-z0-9]){prefix}\d+[a-z]?`，未排除前导 `-`。当主持在 `ledger.md` 主张行误填席位编号 `支持 A-E3` 而非全局编号 `E3` 时，`_ids_after` 会跨越连字符把 `E3` 提取出来，静默绑定到毫不相干的全局证据 `E3`；
   - `rt.py:36` 的 `VENDOR_RE` 未加英文词边界。沙箱实测当正文讨论学术文献库 `Scopus` 或英文词 `octopus` 时，会匹配子串 `opus` 报出“正文提到 opus，可能暴露身份”的误告警；同时漏掉了 `judge.py:28` 已覆盖的 `qwen|kimi|grok|haiku|codex`。
4. **根因分析**：正则边界条件未在模块间对齐（`tasks.py:889` 已正确写成 `(?<![A-Za-z0-9-])`，`judge.py:28` 已加 `(?<![A-Za-z])...(?![A-Za-z])`）。
5. **最小可行修复建议**：将 `judge.py:92` 更新为 `(?<![A-Za-z0-9-])`；将 `rt.py:36` 更新为 `re.compile(r"(?<![A-Za-z])(?:claude|anthropic|chatgpt|openai|gpt-?\d|codex|deepseek|sonnet|opus|haiku|gemini|qwen|kimi|grok)(?![A-Za-z])|深度求索", re.I)`。
6. **验证方法**：新增单测验证 `支持 A-E3` 在 `lint_ledger` 中触发悬空/缺支持告警，且含 `Scopus` 的终稿在 `rt.py check` 中不产生模型名警告。

## 二、待验证风险（依赖宿主运行环境，仅静态分析）

### R-1 [P2 · 待验证风险]：Lite `cancel` 与后台运行进程缺少信号同步，停止瞬间可能被覆写为 `failed`

1. **问题及优先级**：`P2`（后台进程并发竞争风险）。
2. **位置或证据**：`skills/roundtable/engines/lite/scripts/rtl.py` 第 `846–852`、`972–990` 行。
3. **触发条件与实际影响**：`cmd_cancel` 向 systemd 单元或进程组发送停止信号后，未确认进程退出便立即读取并保存 `status="cancelled"`；而后台 `rtl.py run` 未注册 `SIGTERM` 信号处理函数。若子进程 `openclaw agent exec` 先被信号终止返回非零退出码，主进程在被杀前可能捕获异常进入 `run_all` 的 `except` 分支，将 `run.json` 覆写为 `status="failed"` 并通过 `inject_message` 向用户对话额外发送一条报错消息。
4. **待验证原因**：取决于宿主机 `systemd --user` 停止信号投递顺序与子进程退出时序。
5. **最小可行修复建议**：在 `rtl.py` 的后台入口注册 `signal.signal(signal.SIGTERM, ...)` 设置退出标志，并在 `run_all` 写 `done` / `failed` 状态及调用 `inject_message` 前重新读取磁盘 `run.json`——若磁盘状态已为 `cancelled`，直接退出不再回写或投递。
6. **验证方法**：在真实 OpenClaw Linux 环境启动一场 3 轮 Lite 讨论，在模型调用进行中执行 `rtl.py cancel`，检查 5 秒后 `run.json` 状态是否稳定为 `cancelled` 且对话未收到失败提示。

### R-2 [P2 · 待验证风险]：Lite 并发席位与跨会话场次共享同一个 `lite/work` 工作目录

1. **问题及优先级**：`P2`（并发隔离风险）。
2. **位置或证据**：`skills/roundtable/engines/lite/scripts/rtl.py` 第 `46`、`143–148` 行（`WORK = DATA / "work"`）。
3. **触发条件与实际影响**：同一场次内并发执行的 2–6 个线程以及不同会话同时运行的 Lite 场次，调用 `openclaw agent exec` 时均传入同一个 `--cwd lite/work`。若宿主机为该命令开放了本地文件写入或底层 CLI 自动在该目录生成临时缓存文件，会产生跨席位文件覆盖或信息串扰。
4. **待验证原因**：取决于实际部署环境中 `openclaw.json` 对 `roundtable` 智能体配置的 `tools.allow` 策略与底层模型 CLI 行为。
5. **最小可行修复建议**：按场次与席位创建隔离工作目录 `WORK / data["id"] / f"r{n}-{seat}"` 作为 `--cwd`，并在场次收尾后清理空目录。
6. **验证方法**：并发启动两场 Lite 讨论并观察各子进程工作目录互不交叉。

### R-3 [P3 · 待验证风险]：Pro 引文抓取在完成 TCP/TLS 握手后才校验对端公网 IP

1. **问题及优先级**：`P3`（极端 DNS 重绑定下的侧信道风险）。
2. **位置或证据**：`skills/roundtable/engines/pro/scripts/mad/quotes.py` 第 `235–242` 行（`Guard.connect`）。
3. **触发条件与实际影响**：`_check_host` 先做了一次 DNS 解析公网校验，但在 `Guard.connect` 中先调用了 `super().connect()` 完成 TCP 握手（HTTPS 还会发完 TLS ClientHello），随后才检查 `self.sock.getpeername()[0]`。在攻击者可控域名的 TTL=0 DNS 重绑定场景下，虽然响应正文不会被读取，但仍可通过耗时差异探测宿主机内网端口存活状态。
4. **待验证原因**：单机个人工作区场景下利用价值有限；仅在向不可信外部用户开放托管服务时构成实际威胁。
5. **最小可行修复建议**：若未来用于多租户托管环境，可在自定义 `connect()` 中直接使用 `_check_host` 校验通过的公网 IP 建立套接字，HTTPS 通过 `ssl_context.wrap_socket(..., server_hostname=self.host)` 保持证书域名校验。
6. **验证方法**：使用模拟 DNS 重绑定测试桩验证未对私网 IP 发出 `socket.connect` 系统调用。

## 三、可选优化（架构演进与维护成本压降）

### O-1 [P3]：收敛双份重复的 `length_policy` 模块与 Pro 独立计数函数

- **现状与问题**：`engines/lite/scripts/` 与 `engines/plus/scripts/` 下各自维护了一份字节级完全相同的 `length_policy.py`（148 行）、`length-fixtures.json`（152 行）和 `test_length_policy.py`（63 行），而 Pro 的 `mad/check.py:63`（`_cjk_len`）又单独写了一套不剥离 Markdown 链接与标记的计数逻辑；此外 `length_policy.py:69` 的链接提取正则 `r"!?(\[([^\]]*)\])\([^\n]*?\)"` 遇到带括号的百科 URL（如 `[Python](https://en.wikipedia.org/wiki/Python_(programming_language))`）会在第一个右括号处提前截断，把 `_language)` 计入可见字数。
- **推荐方案与取舍**：既然 v1.0.0 已将 `topic_selection.py` 抽到 `skills/roundtable/scripts/` 共享，且 `release.py` 以整个 `skills/roundtable` 为单位打包，无需再为“单引擎独立拷贝”保留双份副本。建议将 `length_policy.py` 与 `length-fixtures.json` 上移至 `skills/roundtable/scripts/`，Lite、Plus、Pro（用于检查 `final.md`“直接回答”150 字上限）统一复用，并把链接 URL 正则升级为支持一层平衡括号 `(?:\([^\n()]*\)|[^\n()])*?`。
- **代价与适用边界**：仅需调整两处 `import` 路径，零运行时开销，立刻减少约 360 行重复代码与双改漏同步风险。

### O-2 [P3]：新增只读 `roundtable.py doctor` 部署环境自检命令并明确开源许可证

- **现状与问题**：`lite/settings.json`、`plus/settings.json` 与 `pro/team-settings.json` 中的模型名（如 `openai/gpt-6.1-sol`、`anthropic/claude-sonnet-5-5`、`deepseek/deepseek-v4-pro`）均为占位示例，新部署用户若漏改其中某个文件（例如漏改 Pro 的 `helper_model` 或 `review_model`），往往在跑完前半程、进入特定阶段派发时才因模型不可用中断；同时仓库根目录尚未放置 `LICENSE` 文件。
- **推荐方案与取舍**：在 `roundtable.py` 新增只读子命令 `doctor`，一次性检查：① Python 版本是否满足 `>= 3.10`；② 四份 JSON 设置文件语法及 `topic_selection` 校验是否通过；③ `openclaw` CLI 与 `systemd-run` 是否存在；④ Claude 自动记忆目录是否存在且已设为只读；⑤（可选联网/本地查询）调用一次 `openclaw models list` 核对三套配置中的模型 ID 是否均已注册。同时由仓库所有者确认后补充 `LICENSE` 文件。
- **代价与适用边界**：约 60–80 行标准库代码，不改变任何现有运行协议，显著降低首次安装排障成本。

### O-3 [P3]：优化 Lite 超长回复分片时的 `<details>` 折叠块闭合体验

- **现状与问题**：`rtl.py:715-730` 在总输出超过 `90,000` 字节且单份终稿也超过 `90,000` 字节时，按 UTF-8 字节边界切分 `part`。虽然字符不会丢失，但 `<details>` 与 `</details>` 会被拆进两条不同的 `chat.inject` 消息，导致前端界面无法正常渲染折叠面板。
- **推荐方案与取舍**：在 `delivery_parts` 切分包裹了 `<details>` 的超长终稿时，在切分块末尾自动补上 `\n\n</details>`，并在下一块开头补上 `<details><summary>答案 X（续）</summary>\n\n`，按段落换行符优先切分。

## 四、分阶段落地执行路线图

建议按以下三个阶段推进修改，每阶段均可独立提交并通过回归测试验收：

### 阶段一：阻断与正确性止血（优先处理，预计改动约 80 行）

- [ ] **修复 Pro 代码块内二级标题误切分**：更新 `engines/pro/scripts/mad/common.py:_heading_spans` 增加围栏状态识别，并在 `test_debate.py` 补充含围栏注释的立场提取单测（对应 `P1-1`）。
- [ ] **修正 Pro 材料覆盖与反证降级逻辑**：拆分 `mad/coverage.py` 的支持/反证覆盖标记并过滤 D 级支持证据，修正 `mad/judge.py:compute_verdict` 保留有效反证与 `推翻` 判定，在 `test_batches123.py` 补充回归单测（对应 `P1-2`）。
- [ ] **统一会话键正则校验并转义路由命令**：在 `scripts/topic_selection.py:selection_path` 强制校验 `SESSION_KEY_RE`，在 `scripts/roundtable.py:cmd_route` 使用 `shlex.quote`，补充 `test_roundtable.py` 注入拦截测试（对应 `P1-3`）。
- [ ] **补齐 Pro 4–6 席角色映射与模板说明**：修复 `mad/tasks.py` 第 `298`、`399` 行的硬编码三席角色名，更新 `templates/judge.md` 与 `engines/pro/MODE.md`，在 `test_six_seats.py` 增加 `cmd_task` 渲染断言（对应 `P1-4`）。

### 阶段二：测试、状态机与发布闭环（次优处理，预计改动约 120 行）

- [ ] **修复无 `openclaw` 环境下的 Lite 单测报错**：在 `engines/lite/scripts/test_rtl.py:382` 注入 `openclaw_bin` 桩函数，确保干净环境 `roundtable.py test` 全绿通过（对应 `P2-1`）。
- [ ] **接入 Pro `round_policy="fixed"` 轮数门控**：在 `mad/check.py`、`mad/judge.py` 校验固定轮数完成度，并在 `mad/tasks.py:cmd_max_rounds` 同步更新 `discussion_rounds`（对应 `P2-2`）。
- [ ] **统一三引擎终态判定并补齐 `cancel` 命令**：为 `plus/scripts/rt.py` 与 `pro/scripts/debate.py` 增加 `cancel` 子命令，升级 `scripts/roundtable.py:runs()` 识别崩溃与已取消场次（对应 `P2-3`）。
- [ ] **完善 `release.py` 打包清单与全模式忙碌检查**：将 `.gitignore` 与 `README.md` 纳入 `MANIFEST`，合并三模式未结束场次检查（对应 `P2-4`）。
- [ ] **收紧台账编号与模型名正则边界**：修复 `mad/judge.py:_ids_after` 的前导连字符漏洞与 `plus/scripts/rt.py:VENDOR_RE` 的英文词边界误报（对应 `P2-5`）。

### 阶段三：并发加固与重复代码收敛（择机演进）

- [ ] **加固 Lite 信号退出状态保护与按席位隔离 `work` 目录**：在 `rtl.py` 增加 `SIGTERM` 处理与状态回写前重检，并将 `--cwd` 拆分为场次席位子目录（对应 `R-1`、`R-2`）。
- [ ] **下沉共享 `length_policy.py` 并新增 `roundtable.py doctor`**：消除 Lite/Plus 363 行重复文件，修复带括号 URL 计数，增加部署前环境体检命令（对应 `O-1`、`O-2`）。