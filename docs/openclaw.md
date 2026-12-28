# 在 OpenClaw 里安装和更新

> **1.1.0 的改动没有在 OpenClaw 真机上测试过。** 开发机上没有 OpenClaw，下面标“离线测过”的，是用替身和临时工作区跑的自动测试。正式使用前，请先按[验收清单](#验收清单)跑一遍。

## 1.1.0 对 OpenClaw 改了什么

`provider/model` 形式的型号，派发方式没有变；投递消息和话题设置也没有变。唯一新增的派发方式在 Lite：型号写成 `codex/…`、`claude/…`、`agy/…`、`hermes/…` 时，直接调用本机对应的命令行，不经过 OpenClaw。

其余改动是修正讨论规则里的错误：

| 模式 | 改动 | 验证 |
|---|---|---|
| 三种 | 答案的代码块里有 `## 标题` 时，正文不再被截断 | 离线测过 |
| 三种 | 可以把本机设置写进 `*.local.json`，更新时不冲突 | 离线测过 |
| Plus | 新增 `rt.py cancel`，放弃的场次不再一直显示“未完成” | 离线测过 |
| Plus | “Scopus”这类词不再被误认成模型名 | 离线测过 |
| Lite | 停止后不会再被改写成“失败”，也不会误报“各方都完成” | 离线测过 |
| Lite | 表态外面多套一层代码块时也能识别 | 离线测过 |
| Lite | 表态理由逐条列出，写明是谁对谁的看法 | 离线测过 |
| Lite | 每次调用用单独的工作目录 | 离线测过 |
| Pro | 已被有效反证推翻的主张，不再改成“未核验” | 离线测过 |
| Pro | D–F 席不再收到错误的职责；固定轮数没跑满时必须说明 | 离线测过 |
| Pro | 新增 `debate.py cancel` | 离线测过 |
| 入口 | 会话键先校验再拼进命令，不能夹带其他命令 | 离线测过 |

审查清单逐条的处理结果见 [review-1.0.0.md](review-1.0.0.md)。

## 首次安装

1. 安装并配置 [OpenClaw](https://github.com/openclaw/openclaw)，准备 Python 3.10 以上。
2. 把仓库克隆到一个新的专用工作区，跑一遍测试：

   ```bash
   git clone https://github.com/WenLiCG/roundtable.git roundtable-workspace
   cd roundtable-workspace
   python3 -I skills/roundtable/scripts/roundtable.py test
   ```

3. 在 OpenClaw 里新建 ID 为 `roundtable` 的智能体，工作区指向这个目录，并选一个主持模型。不要用模板覆盖已有工作区的 `AGENTS.md`。
4. 在 `lite/settings.local.json`、`plus/settings.local.json`、`pro/team-settings.local.json` 里写上你能调用的模型。仓库里的模型名只是示例。
5. 给主持开放流程需要的文件、命令、检索和子任务工具，见各引擎的 `MODE.md` 和 Pro 的 `references/runtime.md`。

Lite 只支持 Linux，后台运行依赖用户级 systemd。输入框上方的模式下拉和席位按钮来自另一个插件 `roundtable-controls`，不在本仓库；没有它也能用默认设置和文字指定。

## 从 1.0.0 更新

先确认没有正在进行的讨论：`python3 -I skills/roundtable/scripts/roundtable.py status`。

**工作区本来就是 `git clone` 的：**

1. 备份整个工作区。
2. 用 `git diff` 看改过哪些设置，把改动抄到对应的 `*.local.json`，再用 `git checkout -- <文件>` 还原。
3. 运行 `git pull`，然后跑测试。以后更新只需要运行 `roundtable.py update`。

**工作区是复制或解压来的：**

1. 把新版本克隆到另一个目录，不要覆盖旧目录。
2. 复制这些记录：`.roundtable/`、`lite/runs/`、`plus/runs/`、`pro/debates/`、`pro/.host/`。
3. 把旧设置里改过的项写进新目录的 `*.local.json`。
4. 在 OpenClaw 里把智能体 `roundtable` 的工作区改成新目录。

**要退回：** 克隆的工作区运行 `update` 完成时打印的那条命令；复制来的把工作区改回旧目录。

## 验收清单

有条件时按顺序做，前两项不调用模型：

- [ ] `roundtable.py test` 全部通过。
- [ ] `roundtable.py route --session-key agent:roundtable:main` 输出的阵容，和 `*.local.json` 里写的一致。
- [ ] Lite：2 席 1 轮，进度和结果能自动发到对话里。
- [ ] Lite：讨论中途停止，几秒后状态仍是 `cancelled`，对话里没有收到失败提示。
- [ ] Plus：3 席 2 轮，成员能写文件，主持能被唤醒，最后收到摘要和 `final.md`。
- [ ] Plus：说“不要了”，主持运行 `rt.py cancel`，之后这一场不再出现在未完成列表里。
- [ ] Pro：选一个小问题跑完整流程，最后的 `check` 通过。
- [ ] `roundtable.py update` 能更新，并且本机设置还在。

出问题时，记下 OpenClaw 版本、场次目录里的 `run.json` 和报错原文。

## 以后要不要改用 discuss.py

`discuss.py` 能让 OpenClaw 和 Hermes 用同一套派发、重试和续跑，`seats/openclaw.py` 已经写好，但只用替身测过。改用之前，先在真机上确认这条命令能返回正文和型号：

```bash
echo "只回答：你好" | openclaw agent exec --model <provider/model> --json --message-file -
```

可用的话，再让 Plus 改用 `discuss.py`。在那之前，OpenClaw 继续用现在的派发方式。
