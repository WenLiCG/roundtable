# Roundtable 维护说明

本仓库是智能体 `roundtable` 的工作区模板。请将其放入你自行配置的 OpenClaw 智能体工作区；新建对话后直接输入问题，不需要启动口令。首次安装、环境要求和公开版本限制见仓库根目录 README.md。

## 结构

- `skills/roundtable/SKILL.md`：统一入口和分流规则。`scripts/roundtable.py`：route / status / test / release / verify-release。`scripts/topic_selection.py`：话题设置（schema 2：模式、席位 A–F、1–5 轮、Pro 裁判与终稿复查），Control UI 插件 `roundtable-controls` 按同一格式写入 `.roundtable/<sha256(会话键)>.json`。
- `engines/lite`：固定脚本主持（`rtl.py`）。`engines/plus`：主持加 `rt.py`。`engines/pro`：证据辩论（`debate.py` 和 `mad/`）。各引擎的 `MODE.md` 是流程，`templates/` 或 `references/` 是任务模板。
- `scripts/discuss.py` 和 `scripts/seats/`：不经过 OpenClaw 会话，直接调用各家命令行，三种模式都能跑，目前给 Hermes 用。Pro 的派发在 `scripts/pro.py`，流程仍按 `engines/pro/MODE.md`，不同之处写在 `engines/pro/references/scripted.md`；材料由 `scripts/materials.py` 保存和附上。一场讨论在不在跑，三种模式都由 `scripts/runner.py` 判断。`hosts/hermes/roundtable/`：Hermes 的技能说明和表单；`hosts/hermes/roundtable-{lite,plus,pro}/`：三个直达命令，只固定模式，做法都在 `roundtable` 里；`hosts/hermes/plugin/`：Hermes 的设置页，只转发给 `discuss.py config`，规则不写在里面。改引擎时，两边的测试都会跑到。改了设置页的 `plugin_api.py`，要在 Hermes 网页的插件页把 `roundtable-settings` 关掉再打开，或者重启网关，才会用上（命令行的 `hermes plugins disable`、`enable` 不行）；改界面或核心不用。
- 数据：`lite/`（settings.json、runs/）、`plus/`（settings.json、runs/）、`pro/`（team-settings.json、debates/、.host/）。根目录 `settings.json` 的 `default_mode` 是没有话题设置时用的模式。

## 改动流程

1. 运行 `python3 -I skills/roundtable/scripts/roundtable.py status`，确认没有未结束的场次在跑。
2. 本机的默认阵容、轮数写在同目录的 `*.local.json`，不改仓库自带的设置文件，否则更新时会冲突；规则改各 `MODE.md`；脚本改动要补测试。新增席位分工时：Plus 改 `engines/plus/templates/focus.md`；Pro 改 `engines/pro/references/templates/seat-<席位>.md`，并同步 `engines/pro/scripts/mad/judge.py` 的 `ROLE_RE`（匿名替换用）。
3. 运行 `python3 -I skills/roundtable/scripts/roundtable.py test`：共用模块和三种模式的测试全部要通过。
4. 运行 `python3 -I skills/roundtable/scripts/roundtable.py release`：测试通过后把唯一版本打包到 `exports/roundtable-openclaw-v<版本>-<时间>.zip`，写入 `skills/roundtable/RELEASE.json`（各文件哈希），旧包移入回收站。`verify-release` 核对当前文件是否与发布记录一致。

更新本机版本：`python3 -I skills/roundtable/scripts/roundtable.py update`。要求工作区是 git 克隆；新版本通过全部测试才切换。

## 席位与匿名

- 席位 A–F，参加讨论的模型 2–6 个且互不相同；总轮数 1–5，包含首轮独立作答。
- Plus 分工：A 建构、B 找错、C 替代与量化、D 落地、E 风险审查、F 使用者视角。
- Pro 职责：A 建构者、B 证伪者、C 替代与量化、D 落地者、E 风险审查者、F 用户代言者；匿名方案名甲乙丙丁戊己；D–F 的默认检索上限为 R0 10 次、辩论 6 次（`pro/team-settings.json` 的 `retrieval_limits`）。

## 隔离

- 智能体 `roundtable` 禁用 sessions_history、sessions_list、sessions_search、memory_search、memory_get。
- Claude 成员会自动载入 `~/.claude/projects/-home-aionui--openclaw-workspace-roundtable/memory/`：这个目录保持清空并设为只读，只留一行说明。
- 本机没有容器运行时，成员隔离只靠任务包约定的读写范围（协议隔离，非强制隔离）。
